from __future__ import annotations

import gc
import math
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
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
from src.origin.plot_policy import GRAPH4_FIXED_STYLE, Graph4FixedStyle
from src.origin.process_snapshot import windows_process_snapshot
from src.origin.text_format import origin_bold_text, origin_chemical_subscripts


ORIGIN_PROCESS_START_TIMEOUT_SECONDS = 3.0
ORIGIN_PROCESS_EXIT_TIMEOUT_SECONDS = 3.0
ORIGIN_PROCESS_POLL_SECONDS = 0.1
# Task-owned Origin processes this project may run at once (all pipeline
# processes in the Windows session together).  RESEARCH_PIPELINE_MAX_ORIGIN
# may lower it; it is never raised above the default.
ORIGIN_MAX_CONCURRENT_INSTANCES = 5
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
        self.close_result: OperationResult | None = None

    def summary(self) -> dict[str, object]:
        close = self.close_result
        return {
            "origin_launch_count": self.launch_count,
            "origin_lease_count": self.lease_count,
            "final_close_ok": None if close is None else close.ok,
            "final_close_message": "" if close is None else close.message,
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
        self.close_result = operations.close()
        return self.close_result


@contextmanager
def shared_origin_session() -> Iterator[_SharedOriginSession]:
    """Reuse one task-owned Origin process for the products of one command.

    Origin is still launched lazily by the first ``connect_origin`` call and
    the same pre-existing-process refusal applies.  Nested scopes join the
    outer one.  The process is closed and verified when the scope exits.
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
    empty; the machine-wide slot limit still applies to every launch.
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

    def worker() -> None:
        try:
            import pythoncom
        except ImportError:  # pragma: no cover - non-Windows
            pythoncom = None
        if pythoncom is not None:
            pythoncom.CoInitialize()
        try:
            with shared_origin_session():
                while True:
                    try:
                        index = pending.get_nowait()
                    except queue.Empty:
                        return
                    try:
                        results[index] = jobs[index]()
                    except Exception as exc:
                        results[index] = exc
        finally:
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
        owned_pids = _wait_for_new_origin_process_ids(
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
        ownership_ambiguous=len(owned_pids) > 1,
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


def _named_sync_handle(kind: str, limit: int = 0) -> Any:
    key = f"{kind}:{limit}"
    handle = _SYNC_HANDLES.get(key)
    if handle is None:
        import win32event

        if kind == "mutex":
            handle = win32event.CreateMutex(None, False, _ORIGIN_LAUNCH_MUTEX_NAME)
        else:
            # One kernel semaphore per limit value: processes sharing a limit
            # share its slots.
            handle = win32event.CreateSemaphore(None, limit, limit, f"{_ORIGIN_SLOT_SEMAPHORE_NAME}.{limit}")
        handle = _SYNC_HANDLES.setdefault(key, handle)
    return handle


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
    """Reserve one machine-wide task-owned Origin slot; returns its release."""

    try:
        import win32event
    except ImportError:
        return lambda: None
    limit = _max_concurrent_origin_instances()
    handle = _named_sync_handle("semaphore", limit)
    if win32event.WaitForSingleObject(handle, int(ORIGIN_SLOT_WAIT_SECONDS * 1000)) != win32event.WAIT_OBJECT_0:
        raise RuntimeError(
            "Timed out waiting for a free Origin slot; "
            f"at most {limit} task-owned Origin processes may run at once."
        )
    released = False

    def release() -> None:
        nonlocal released
        if not released:
            released = True
            win32event.ReleaseSemaphore(handle, 1)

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


def _wait_for_new_origin_process_ids(
    pre_existing_pids: set[int],
    *,
    timeout_seconds: float,
) -> set[int]:
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    while True:
        current = origin_process_ids()
        owned = current - set(pre_existing_pids)
        if owned or time.monotonic() >= deadline:
            return owned
        time.sleep(ORIGIN_PROCESS_POLL_SECONDS)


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
    project-wide launch lock until the new PID appears; only those PIDs are
    later waited on or terminated.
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
        process exited without starting Origin.
        """

        if self._release_slot is not None:
            raise RuntimeError("This Origin launch was already started.")
        release = _acquire_origin_slot()
        try:
            with _origin_launch_lock():
                self.baseline_pids = origin_process_ids()
                yield self
                if timeout_seconds is None:
                    timeout_seconds = ORIGIN_PROCESS_START_TIMEOUT_SECONDS
                deadline = time.monotonic() + max(0.0, float(timeout_seconds))
                while True:
                    added = origin_process_ids() - self.baseline_pids
                    if added or time.monotonic() >= deadline or (gave_up is not None and gave_up()):
                        break
                    time.sleep(ORIGIN_PROCESS_POLL_SECONDS)
        except BaseException:
            release()
            raise
        self.owned_pids = added
        self.ambiguous = len(added) > 1
        self._release_slot = release

    def remaining(self) -> set[int]:
        return origin_process_ids() & self.owned_pids if self.owned_pids else set()

    def finish(self, *, timeout_seconds: float | None = None) -> dict[str, object]:
        """Wait for the owned Origin to exit, force-close leftovers we provably own, free the slot."""

        if timeout_seconds is None:
            timeout_seconds = ORIGIN_HELPER_EXIT_TIMEOUT_SECONDS
        try:
            remaining = _wait_for_owned_origin_exit(self.owned_pids, timeout_seconds=timeout_seconds)
            summary: dict[str, object] = {
                "owned_pids": sorted(self.owned_pids),
                "ownership_ambiguous": self.ambiguous,
                "exited": not remaining,
            }
            if remaining:
                summary["remaining_pids"] = sorted(remaining)
                if self.ambiguous:
                    summary["termination"] = "skipped: more than one Origin PID appeared during the launch"
                else:
                    summary["termination"] = _terminate_owned_origin_processes(remaining)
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
