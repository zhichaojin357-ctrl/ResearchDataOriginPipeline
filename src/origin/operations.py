from __future__ import annotations

import gc
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

from src.origin.ops_mixins.common import (
    COLOR_MAP,
    EXPORT_FORMATS,
    MAX_EXPORT_DPI,
    MIN_EXPORT_DPI,
    ORIGIN_XML_STYLE_CLIPBOARD_FORMAT,
    PLOT_FORMAT_OPTION_MAP,
    PLOT_TYPES,
    RASTER_EXPORT_FORMATS,
    SYMBOL_SHAPES,
    THEME_APPLY_PAGE,
    OperationResult,
    _parse_csv,
    _plotxy_data_reference,
    _read_origin_xml_style_clipboard,
    _wait_for_file,
    normalize_export_path,
    quote_labtalk,
    quote_origin_markup,
    quote_origin_text,
    safe_origin_name,
    to_origin_path,
    visible_origin_label,
)
from src.origin.legend_layout import (
    _find_graph_object,
    _finite_graph_label_pair,
    _graph_object_float,
    _graph_object_infos,
    _iter_graph_objects,
    _normalize_plot_format_contracts,
    _origin_numeric_or_missing,
    _origin_plot_contract_value,
    avoid_native_legend_overlap,
    update_native_legend,
)
from src.origin.ops_mixins.graph_objects import GraphObjectsMixin
from src.origin.ops_mixins.plotting import PlottingMixin
from src.origin.ops_mixins.project_io import ProjectIoMixin
from src.origin.ops_mixins.styling import StylingMixin
from src.origin.process_snapshot import process_command_line, windows_process_snapshot


ORIGIN_PROCESS_START_TIMEOUT_SECONDS = 3.0
ORIGIN_PROCESS_EXIT_TIMEOUT_SECONDS = 3.0
ORIGIN_PROCESS_POLL_SECONDS = 0.1
# After a launch body fails, how long to look for an Origin it may already
# have started, so that process can still be closed.
ORIGIN_FAILED_LAUNCH_CAPTURE_SECONDS = 2.0
# Task-owned Origin processes this project may run at once (all pipeline
# processes in the Windows session together).  RESEARCH_PIPELINE_MAX_ORIGIN
# lowers the limit for one command; the machine-wide cap stays at the default.
ORIGIN_MAX_CONCURRENT_INSTANCES = 5
# COM starts an automation server with "-Embedding" (or "/Embedding") on its
# command line; an Origin the user opens from the desktop never has it.
_COM_EMBEDDING_ARGUMENT = re.compile(r"(?:^|\s)[-/]embedding(?:\s|$)", re.IGNORECASE)
ORIGIN_SLOT_WAIT_SECONDS = 3600.0
_ORIGIN_LAUNCH_MUTEX_NAME = r"Local\ResearchDataOriginPipeline.OriginLaunch"
_ORIGIN_SLOT_SEMAPHORE_NAME = r"Local\ResearchDataOriginPipeline.OriginSlots"



def connect_origin(entrypoint: str = "Origin.Application", *, visible: bool = False, isolated: bool = True) -> "OriginOperations":
    """Start a task-owned Origin COM session and wrap it in the stable adapter.

    The pipeline must never attach to an Origin instance that may belong to the
    user.  ``DispatchEx`` is still used for isolation, but the process preflight
    is the fail-closed ownership boundary for every caller of this shared helper.

    Inside :func:`shared_origin_session` consecutive callers lease the same
    task-owned process instead of paying Origin start-up, first-project
    warm-up and shutdown for every product.  Each lease starts from a fresh
    ``NewProject`` and returns to one when closed, so no workbook or graph is
    carried from one product to the next.
    """
    session = _SHARED_ORIGIN_SESSION.get()
    if session is not None and isolated and not visible:
        return session.lease(entrypoint)
    return _launch_origin(entrypoint, visible=visible, isolated=isolated)


_SHARED_ORIGIN_SESSION: ContextVar["_SharedOriginSession | None"] = ContextVar(
    "rdop_shared_origin_session",
    default=None,
)


class _SharedOriginSession:
    """One task-owned Origin process reused by sequential, non-nested leases."""

    def __init__(self) -> None:
        self.operations: OriginOperations | None = None
        self.entrypoint = ""
        self.leased = False
        self.launch_count = 0
        self.lease_count = 0
        # Every process close of this session, plus those of parallel worker
        # sessions started under it (see run_origin_jobs).
        self.close_results: list[OperationResult] = []
        self.worker_close_results: list[OperationResult] = []

    @property
    def close_result(self) -> OperationResult | None:
        return self.close_results[-1] if self.close_results else None

    def summary(self) -> dict[str, object]:
        closes = [*self.close_results, *self.worker_close_results]
        failed = [close for close in closes if not close.ok]
        return {
            "origin_launch_count": self.launch_count,
            "origin_lease_count": self.lease_count,
            "origin_close_count": len(closes),
            "final_close_ok": None if not closes else not failed,
            "final_close_message": (
                "" if not closes
                else "; ".join(close.message for close in failed) if failed
                else closes[-1].message
            ),
        }

    def lease(self, entrypoint: str) -> "OriginOperations":
        if self.leased:
            raise RuntimeError(
                "Origin is already running for this task; nested Origin sessions are not supported."
            )
        if self.operations is not None and self.entrypoint == entrypoint:
            try:
                self.operations.app.NewProject()
            except Exception:
                self.shutdown()
        elif self.operations is not None:
            self.shutdown()
        if self.operations is None:
            self.operations = _launch_origin(entrypoint, visible=False, isolated=True)
            self.entrypoint = entrypoint
            self.launch_count += 1
        self.leased = True
        self.lease_count += 1
        return _LeasedOriginOperations(self.operations.app, session=self)

    def release(self) -> OperationResult:
        self.leased = False
        operations = self.operations
        if operations is None:
            return OperationResult(True, "Origin already closed")
        try:
            # Releases the saved/loaded project files exactly as Exit did, so
            # the caller can remove its runtime directory immediately.
            operations.app.NewProject()
        except Exception as exc:
            closed = self.shutdown()
            return OperationResult(
                closed.ok,
                f"Shared Origin reset failed ({type(exc).__name__}: {exc}); {closed.message}",
                dict(closed.payload),
            )
        return OperationResult(
            True,
            "Origin project reset; task-owned process kept for the next product",
            {"owned_process_ids": sorted(operations._owned_process_ids), "shared_session": True},
        )

    def shutdown(self) -> OperationResult:
        operations = self.operations
        self.operations = None
        self.entrypoint = ""
        if operations is None:
            return OperationResult(True, "Origin already closed")
        closed = operations.close()
        self.close_results.append(closed)
        return closed


@contextmanager
def shared_origin_session() -> Iterator[_SharedOriginSession]:
    """Reuse one task-owned Origin process for the products of one command.

    Origin is still launched lazily by the first ``connect_origin`` call, next
    to any Origin the user has open.  Nested scopes join the outer one.  The
    process is closed and verified when the scope exits; ``summary()`` reports
    whether every close of the session (and of its parallel workers) succeeded.
    """
    active = _SHARED_ORIGIN_SESSION.get()
    if active is not None:
        yield active
        return
    session = _SharedOriginSession()
    token = _SHARED_ORIGIN_SESSION.set(session)
    try:
        yield session
    finally:
        _SHARED_ORIGIN_SESSION.reset(token)
        session.shutdown()


def auto_origin_workers(job_count: int) -> int:
    """Worker count that minimises modelled wall time for ``job_count`` products.

    Launches are serialized (start-up L ~ 4.7 s each) while products run in
    parallel (P ~ 7 s each after warm-up), so T(k) ~ k*L + ceil(n/k)*P has its
    minimum near k = sqrt(n*P/L) ~ sqrt(1.5 n).  One or two products keep a
    single shared process, which also serves any later work of the command.
    """
    if job_count <= 2:
        return 1
    return max(1, min(ORIGIN_MAX_CONCURRENT_INSTANCES, round((1.5 * job_count) ** 0.5)))


def run_origin_jobs(jobs: list, *, max_workers: int = 1) -> list:
    """Run Origin-bound callables, optionally on parallel task-owned processes.

    Returns one entry per job in input order: the job's return value, or the
    ``Exception`` it raised.  With ``max_workers <= 1`` the jobs run in the
    calling thread (inside any active :func:`shared_origin_session`).  With
    more workers each thread initialises COM, keeps its own shared Origin
    session for the jobs it takes, and closes that process when the queue is
    empty; the machine-wide slot limit still applies to every launch.  Each
    worker's close result is added to the caller's active shared session, so
    a failed final close is not lost.
    """
    results: list = [None] * len(jobs)
    workers = max(1, min(int(max_workers or 1), len(jobs), _max_concurrent_origin_instances()))
    if workers <= 1:
        for index, job in enumerate(jobs):
            try:
                results[index] = job()
            except Exception as exc:  # recorded per product, as before
                results[index] = exc
        return results

    import queue
    import threading

    try:
        # Importing pythoncom initialises COM for the importing thread.  Do it
        # here so the caller keeps a COM apartment for its own later Origin
        # work (e.g. the DRS/Tauc bundle) even when workers import it first.
        import pythoncom  # noqa: F401
    except ImportError:  # pragma: no cover - non-Windows
        pass

    pending: "queue.SimpleQueue[int]" = queue.SimpleQueue()
    for index in range(len(jobs)):
        pending.put(index)
    parent_session = _SHARED_ORIGIN_SESSION.get()

    def worker() -> None:
        try:
            import pythoncom
        except ImportError:  # pragma: no cover - non-Windows
            pythoncom = None
        if pythoncom is not None:
            pythoncom.CoInitialize()
        session: _SharedOriginSession | None = None
        try:
            with shared_origin_session() as session:
                while True:
                    try:
                        index = pending.get_nowait()
                    except queue.Empty:
                        return
                    try:
                        results[index] = jobs[index]()
                    except Exception as exc:
                        # Drop the traceback: its frames may hold this
                        # thread's COM proxies past CoUninitialize.
                        results[index] = exc.with_traceback(None)
        finally:
            if parent_session is not None and session is not None:
                parent_session.worker_close_results.extend(session.close_results)
            if pythoncom is not None:
                pythoncom.CoUninitialize()

    threads = [threading.Thread(target=worker, name=f"origin-worker-{n}", daemon=True) for n in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def _launch_origin(entrypoint: str, *, visible: bool, isolated: bool) -> "OriginOperations":
    """Launch a new Origin process and record exactly the PIDs it added.

    ``Origin.Application`` with ``DispatchEx`` always creates a new process; it
    never attaches to a user's Origin.  Other Origin windows may therefore stay
    open.  Launches are serialized across threads and pipeline processes so the
    before/after PID difference identifies only this launch, and a machine-wide
    slot limit caps how many task-owned Origin processes run at once.
    """
    release_slot = _acquire_origin_slot()
    try:
        with _origin_launch_lock():
            operations = _launch_origin_unlocked(entrypoint, visible=visible, isolated=isolated)
    except BaseException:
        release_slot()
        raise
    operations._release_slot = release_slot
    return operations


def _launch_origin_unlocked(entrypoint: str, *, visible: bool, isolated: bool) -> "OriginOperations":
    pre_existing_pids = origin_process_ids()

    import win32com.client

    if isolated and hasattr(win32com.client, "DispatchEx"):
        app = win32com.client.DispatchEx(entrypoint)
    else:
        app = win32com.client.Dispatch(entrypoint)
    try:
        app.Visible = 1 if visible else 0
    except Exception:
        pass
    try:
        owned_pids, ambiguous = _wait_for_task_origin_process_ids(
            pre_existing_pids,
            timeout_seconds=ORIGIN_PROCESS_START_TIMEOUT_SECONDS,
        )
    except Exception:
        try:
            app.Exit()
        except Exception:
            pass
        raise
    if not owned_pids:
        try:
            app.Exit()
        except Exception:
            pass
        raise RuntimeError(
            "Origin COM started but no new Origin process ID could be captured; "
            "refusing to continue without a verifiable task-owned process."
        )
    return OriginOperations(
        app,
        owned_process_ids=owned_pids,
        ownership_ambiguous=ambiguous,
    )


def _max_concurrent_origin_instances() -> int:
    import os

    raw = str(os.environ.get("RESEARCH_PIPELINE_MAX_ORIGIN") or "").strip()
    try:
        requested = int(raw) if raw else ORIGIN_MAX_CONCURRENT_INSTANCES
    except ValueError:
        requested = ORIGIN_MAX_CONCURRENT_INSTANCES
    return max(1, min(ORIGIN_MAX_CONCURRENT_INSTANCES, requested))


_SYNC_HANDLES: dict[str, Any] = {}
_LOCAL_SLOTS: dict[int, threading.Semaphore] = {}
_LOCAL_SLOTS_LOCK = threading.Lock()


def _named_sync_handle(kind: str) -> Any:
    handle = _SYNC_HANDLES.get(kind)
    if handle is None:
        import win32event

        if kind == "mutex":
            handle = win32event.CreateMutex(None, False, _ORIGIN_LAUNCH_MUTEX_NAME)
        else:
            # One machine-wide count for every pipeline process, whatever
            # limit each command chose for itself.
            handle = win32event.CreateSemaphore(
                None,
                ORIGIN_MAX_CONCURRENT_INSTANCES,
                ORIGIN_MAX_CONCURRENT_INSTANCES,
                _ORIGIN_SLOT_SEMAPHORE_NAME,
            )
        handle = _SYNC_HANDLES.setdefault(kind, handle)
    return handle


def _local_origin_slots(limit: int) -> threading.Semaphore:
    with _LOCAL_SLOTS_LOCK:
        return _LOCAL_SLOTS.setdefault(limit, threading.Semaphore(limit))


@contextmanager
def _origin_launch_lock() -> Iterator[None]:
    try:
        import win32event
    except ImportError:  # non-Windows test environments: launches are already sequential
        yield
        return
    handle = _named_sync_handle("mutex")
    result = win32event.WaitForSingleObject(handle, int(ORIGIN_SLOT_WAIT_SECONDS * 1000))
    if result not in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED):
        raise RuntimeError("Timed out waiting for another Origin launch to finish.")
    try:
        yield
    finally:
        win32event.ReleaseMutex(handle)


def _acquire_origin_slot():
    """Reserve one task-owned Origin slot; returns its release.

    A command may run at most ``RESEARCH_PIPELINE_MAX_ORIGIN`` Origin
    processes, and all pipeline processes together at most
    ``ORIGIN_MAX_CONCURRENT_INSTANCES``.
    """

    try:
        import win32event
    except ImportError:
        return lambda: None
    limit = _max_concurrent_origin_instances()
    local = _local_origin_slots(limit)
    if not local.acquire(timeout=ORIGIN_SLOT_WAIT_SECONDS):
        raise RuntimeError(
            "Timed out waiting for a free Origin slot; "
            f"at most {limit} task-owned Origin processes may run at once."
        )
    handle = _named_sync_handle("semaphore")
    if win32event.WaitForSingleObject(handle, int(ORIGIN_SLOT_WAIT_SECONDS * 1000)) != win32event.WAIT_OBJECT_0:
        local.release()
        raise RuntimeError(
            "Timed out waiting for a free Origin slot; at most "
            f"{ORIGIN_MAX_CONCURRENT_INSTANCES} task-owned Origin processes may run at once on this computer."
        )
    released = False

    def release() -> None:
        nonlocal released
        if not released:
            released = True
            win32event.ReleaseSemaphore(handle, 1)
            local.release()

    return release


def origin_process_ids() -> set[int]:
    """Return running Origin-family PIDs, failing closed if inspection fails."""

    try:
        records = windows_process_snapshot()
    except Exception as exc:
        raise RuntimeError(
            "Could not inspect existing Origin processes safely: " + str(exc)
        ) from exc
    return {
        process_id
        for process_id, name, thread_count in records
        if name.casefold().startswith("origin") and thread_count > 0
    }


def origin_launch_kind(process_id: int) -> str:
    """How an Origin process was started, read from its command line.

    ``"automation"``: started through COM (``-Embedding``), as every pipeline
    launch is.  ``"desktop"``: opened by a person.  ``"unknown"``: Windows does
    not reveal the command line (e.g. an elevated process).
    """

    return _origin_launch_kind_from_command_line(process_command_line(process_id))


def _origin_launch_kind_from_command_line(command: str | None) -> str:
    if command is None:
        return "unknown"
    return "automation" if _COM_EMBEDDING_ARGUMENT.search(command) else "desktop"


def _wait_for_task_origin_process_ids(
    pre_existing_pids: set[int],
    *,
    timeout_seconds: float,
    gave_up: Any = None,
) -> tuple[set[int], bool]:
    """Wait for the Origin this launch started; return (PIDs, ownership ambiguous).

    Only a new COM-started Origin can be the task's.  An Origin the user opens
    during the launch window is ignored, so it can never be waited on or
    force-closed as the task's process.  A new Origin whose command line
    cannot be read is claimed only when no COM-started one appears, and then
    as ambiguous (waited for, never force-closed); so is more than one new
    COM-started Origin.
    """

    kinds: dict[int, str] = {}
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    while True:
        for process_id in origin_process_ids() - set(pre_existing_pids):
            if process_id not in kinds:
                kinds[process_id] = origin_launch_kind(process_id)
        automation = {pid for pid, kind in kinds.items() if kind == "automation"}
        if automation or time.monotonic() >= deadline or (gave_up is not None and gave_up()):
            break
        time.sleep(ORIGIN_PROCESS_POLL_SECONDS)
    if automation:
        return automation, len(automation) > 1
    unknown = {pid for pid, kind in kinds.items() if kind == "unknown"}
    return unknown, bool(unknown)


def _wait_for_owned_origin_exit(
    owned_pids: set[int],
    *,
    timeout_seconds: float,
) -> set[int]:
    if not owned_pids:
        return set()
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    while True:
        remaining = origin_process_ids() & owned_pids
        if not remaining or time.monotonic() >= deadline:
            return remaining
        time.sleep(ORIGIN_PROCESS_POLL_SECONDS)


def _terminate_owned_origin_processes(owned_pids: set[int]) -> dict[str, object]:
    """Force-close only captured PIDs which still identify an Origin process."""

    requested = sorted({int(pid) for pid in owned_pids if int(pid) > 0})
    terminated: list[int] = []
    failures: list[dict[str, object]] = []
    if requested:
        try:
            import win32api

            current_names = {pid: name for pid, name, _threads in windows_process_snapshot()}
        except Exception as exc:
            failures = [{"pid": pid, "error": str(exc)} for pid in requested]
        else:
            for process_id in requested:
                name = current_names.get(process_id)
                if name is None:
                    terminated.append(process_id)
                    continue
                if not name.casefold().startswith("origin"):
                    failures.append({"pid": process_id, "error": "PID no longer identifies an Origin process"})
                    continue
                if origin_launch_kind(process_id) == "desktop":
                    failures.append({"pid": process_id, "error": "PID now identifies an Origin opened by the user"})
                    continue
                try:
                    handle = win32api.OpenProcess(0x0001, False, process_id)  # PROCESS_TERMINATE
                    try:
                        win32api.TerminateProcess(handle, 1)
                    finally:
                        handle.Close()
                except Exception as exc:
                    failures.append({"pid": process_id, "error": str(exc)})
                else:
                    terminated.append(process_id)
    return {
        "ok": not failures,
        "requested_pids": requested,
        "terminated_pids": terminated,
        "failures": failures,
    }


ORIGIN_HELPER_START_TIMEOUT_SECONDS = 180.0
ORIGIN_HELPER_EXIT_TIMEOUT_SECONDS = 30.0


class ExternalOriginLaunch:
    """Track an Origin process started outside ``connect_origin``.

    ``originpro`` (``OriginExt.Application``) and the PowerShell/Python helper
    scripts (``New-Object -ComObject Origin.Application``) create a new Origin
    process exactly like ``connect_origin`` does, so the user's own Origin
    windows may stay open.  :meth:`window` reserves a task slot and holds the
    project-wide launch lock until the new COM-started PID appears; only
    those PIDs are later waited on or terminated.  Callers always pair
    :meth:`window` with :meth:`finish` (in a ``finally``), which frees the slot.
    """

    def __init__(self) -> None:
        self.baseline_pids: set[int] = set()
        self.owned_pids: set[int] = set()
        self.ambiguous = False
        self._release_slot: Any = None

    @contextmanager
    def window(
        self,
        *,
        gave_up: Any = None,
        timeout_seconds: float | None = None,
    ) -> Iterator["ExternalOriginLaunch"]:
        """Run the body that starts Origin, then capture the PIDs it added.

        ``gave_up`` (optional callable) ends the wait early, e.g. when a helper
        process exited without starting Origin.  If the body raises after it
        started Origin, that process is still captured so :meth:`finish` can
        close it.
        """

        if self._release_slot is not None:
            raise RuntimeError("This Origin launch was already started.")
        release = _acquire_origin_slot()
        try:
            with _origin_launch_lock():
                self.baseline_pids = origin_process_ids()
                try:
                    yield self
                except BaseException:
                    self._capture(timeout_seconds=ORIGIN_FAILED_LAUNCH_CAPTURE_SECONDS, gave_up=None)
                    raise
                self._capture(
                    timeout_seconds=ORIGIN_PROCESS_START_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds,
                    gave_up=gave_up,
                )
        except BaseException:
            if self.owned_pids:
                # A started Origin still holds its slot until finish() closes it.
                self._release_slot = release
            else:
                release()
            raise
        self._release_slot = release

    def _capture(self, *, timeout_seconds: float, gave_up: Any) -> None:
        self.owned_pids, self.ambiguous = _wait_for_task_origin_process_ids(
            self.baseline_pids,
            timeout_seconds=timeout_seconds,
            gave_up=gave_up,
        )

    def remaining(self) -> set[int]:
        return origin_process_ids() & self.owned_pids if self.owned_pids else set()

    def finish(self, *, timeout_seconds: float | None = None) -> dict[str, object]:
        """Wait for the owned Origin to exit, force-close leftovers we provably own, free the slot.

        ``exited`` reports whether the task's Origin closed by itself.  When
        ownership is ambiguous it is true once any captured PID has exited
        (the task's own process), as in ``OriginOperations.close``.
        """

        if timeout_seconds is None:
            timeout_seconds = ORIGIN_HELPER_EXIT_TIMEOUT_SECONDS
        try:
            remaining = _wait_for_owned_origin_exit(self.owned_pids, timeout_seconds=timeout_seconds)
            exited = bool(self.owned_pids - remaining) if self.ambiguous else not remaining
            summary: dict[str, object] = {
                "owned_pids": sorted(self.owned_pids),
                "ownership_ambiguous": self.ambiguous,
                "exited": exited,
            }
            if remaining:
                summary["remaining_pids"] = sorted(remaining)
                if self.ambiguous:
                    summary["termination"] = "skipped: the launch's Origin PID could not be identified uniquely"
                else:
                    summary["termination"] = _terminate_owned_origin_processes(remaining)
                    summary["remaining_after_termination"] = sorted(
                        _wait_for_owned_origin_exit(remaining, timeout_seconds=ORIGIN_PROCESS_EXIT_TIMEOUT_SECONDS)
                    )
            return summary
        finally:
            release, self._release_slot = self._release_slot, None
            if release is not None:
                release()


@dataclass
class OriginHelperRun:
    completed: Any
    origin: dict[str, object]

    @property
    def origin_exited(self) -> bool:
        return bool(self.origin.get("exited", True))

    def leftover_message(self) -> str:
        return (
            "Task-owned Origin PID(s) remained after the helper finished: "
            + ", ".join(str(pid) for pid in self.origin.get("remaining_pids", []))
        )


def run_origin_helper_process(
    command: list[str],
    *,
    timeout_seconds: float,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
    encoding: str | None = None,
) -> OriginHelperRun:
    """Run a helper process that starts and closes its own Origin.

    The helper may run while other Origin windows are open.  Its Origin PID is
    identified under the launch lock, waited for after the helper exits and
    force-closed only if it is provably ours.  Output is buffered in temporary
    files so a chatty helper cannot block on a full pipe.
    """

    import locale
    import subprocess
    import tempfile

    text_encoding = encoding or locale.getpreferredencoding(False)
    launch = ExternalOriginLaunch()
    process: Any = None
    with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
        try:
            with launch.window(
                gave_up=lambda: process is not None and process.poll() is not None,
                timeout_seconds=ORIGIN_HELPER_START_TIMEOUT_SECONDS,
            ):
                process = subprocess.Popen(
                    command,
                    cwd=None if cwd is None else str(cwd),
                    env=env,
                    stdout=stdout_file,
                    stderr=stderr_file,
                )
            try:
                returncode = process.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
        finally:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
            origin = launch.finish()
        stdout_file.seek(0)
        stderr_file.seek(0)
        stdout = stdout_file.read().decode(text_encoding, errors="replace")
        stderr = stderr_file.read().decode(text_encoding, errors="replace")
    completed = subprocess.CompletedProcess(command, returncode, stdout, stderr)
    return OriginHelperRun(completed, origin)


class OriginOperations(
    ProjectIoMixin,
    PlottingMixin,
    StylingMixin,
    GraphObjectsMixin,
):
    """Stable, named Origin operation functions backed by Origin COM."""

    def __init__(
        self,
        app: Any,
        *,
        owned_process_ids: Iterable[int] | None = None,
        ownership_ambiguous: bool = False,
    ):
        self.app = app
        self._owned_process_ids = {
            int(process_id)
            for process_id in (owned_process_ids or ())
            if int(process_id) > 0
        }
        # More than one new Origin PID appeared during launch: one of them may
        # be a window the user opened at that moment, so none is force-killed.
        self._ownership_ambiguous = bool(ownership_ambiguous)
        self._release_slot = None

    def close(self) -> OperationResult:
        try:
            return self._close_process()
        finally:
            release_slot, self._release_slot = self._release_slot, None
            if release_slot is not None:
                release_slot()

    def _close_process(self) -> OperationResult:
        app = self.app
        self.app = None
        owned_pids = set(self._owned_process_ids)
        self._owned_process_ids.clear()
        if app is None:
            return OperationResult(True, "Origin already closed")
        exit_error = ""
        try:
            app.Exit()
        except Exception as exc:
            exit_error = str(exc)
        finally:
            del app
            try:
                import pythoncom

                pythoncom.CoFreeUnusedLibraries()
            except Exception:
                pass
            gc.collect()
        try:
            remaining = _wait_for_owned_origin_exit(
                owned_pids,
                timeout_seconds=ORIGIN_PROCESS_EXIT_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            remaining = set(owned_pids)
            inspection_error = str(exc)
        else:
            inspection_error = ""
        termination = {
            "ok": True,
            "requested_pids": [],
            "terminated_pids": [],
            "failures": [],
        }
        ambiguous = self._ownership_ambiguous
        if remaining and not ambiguous:
            termination = _terminate_owned_origin_processes(remaining)
            try:
                remaining = _wait_for_owned_origin_exit(
                    remaining,
                    timeout_seconds=ORIGIN_PROCESS_EXIT_TIMEOUT_SECONDS,
                )
            except Exception as exc:
                inspection_error = str(exc)
        ownership_unverifiable = bool(exit_error and not owned_pids)
        if ambiguous:
            # Our process is the one that exited after COM Exit; any other
            # candidate is left running untouched.
            ok = bool(owned_pids - remaining) and not inspection_error
        else:
            ok = not remaining and not inspection_error and not ownership_unverifiable
        forced = bool(termination.get("requested_pids"))
        message = (
            "Origin closed and COM proxy released"
            if ok and not forced and not exit_error
            else "Task-owned Origin process force-closed and COM proxy released"
            if ok and forced
            else "Origin process exit verified after COM Exit returned an error"
            if ok
            else "Origin close could not verify task-owned process termination"
        )
        return OperationResult(
            ok,
            message,
            {
                "owned_process_ids": sorted(owned_pids),
                "graceful_exit": not exit_error and not forced,
                "exit_error": exit_error,
                "forced_process_termination": forced,
                "termination": termination,
                "remaining_process_ids": sorted(remaining),
                "inspection_error": inspection_error,
                "ownership_unverifiable": ownership_unverifiable,
                "ownership_ambiguous": ambiguous,
            },
        )


class _LeasedOriginOperations(OriginOperations):
    """Operations bound to a shared session; ``close`` resets instead of exiting."""

    def __init__(self, app: Any, *, session: _SharedOriginSession):
        super().__init__(app)
        self._session = session

    def close(self) -> OperationResult:
        if self.app is None:
            return OperationResult(True, "Origin already closed")
        self.app = None
        return self._session.release()
