from __future__ import annotations

import pytest

from src.origin import operations
from src.origin.operations import OperationResult, OriginOperations, connect_origin, shared_origin_session


class FakeApp:
    def __init__(self, *, fail_reset: bool = False) -> None:
        self.new_project_calls = 0
        self.fail_reset = fail_reset

    def NewProject(self) -> None:
        self.new_project_calls += 1
        if self.fail_reset:
            raise RuntimeError("COM server unavailable")


class FakeOwnedOperations(OriginOperations):
    def __init__(self, app: FakeApp, closed: list[FakeApp]) -> None:
        super().__init__(app, owned_process_ids=[4321])
        self._closed = closed

    def close(self) -> OperationResult:
        self._closed.append(self.app)
        self.app = None
        return OperationResult(True, "Origin closed and COM proxy released")


@pytest.fixture
def launches(monkeypatch: pytest.MonkeyPatch):
    record: dict[str, list] = {"apps": [], "closed": []}

    def fake_launch(entrypoint: str, *, visible: bool, isolated: bool) -> OriginOperations:
        app = FakeApp()
        record["apps"].append(app)
        return FakeOwnedOperations(app, record["closed"])

    monkeypatch.setattr(operations, "_launch_origin", fake_launch)
    return record


def test_without_scope_every_connect_launches_its_own_origin(launches) -> None:
    first = connect_origin()
    second = connect_origin()

    assert len(launches["apps"]) == 2
    assert first.app is not second.app


def test_scope_reuses_one_process_and_resets_project_between_products(launches) -> None:
    with shared_origin_session() as session:
        first = connect_origin()
        app = first.app
        assert first.close().ok
        second = connect_origin()
        assert second.app is app
        assert second.close().ok
        assert launches["closed"] == []

    assert len(launches["apps"]) == 1
    # lease 2 reset + release 1 + release 2
    assert app.new_project_calls == 3
    assert launches["closed"] == [app]
    assert session.summary()["origin_launch_count"] == 1
    assert session.summary()["origin_lease_count"] == 2
    assert session.summary()["final_close_ok"] is True


def test_failed_reset_closes_process_and_next_product_starts_fresh(launches) -> None:
    with shared_origin_session():
        first = connect_origin()
        broken = first.app
        broken.fail_reset = True
        released = first.close()
        assert released.ok
        assert "reset failed" in released.message
        assert launches["closed"] == [broken]

        second = connect_origin()
        assert second.app is not broken
        second.close()

    assert len(launches["apps"]) == 2


def test_nested_connect_inside_scope_is_refused(launches) -> None:
    with shared_origin_session():
        lease = connect_origin()
        with pytest.raises(RuntimeError, match="nested Origin sessions"):
            connect_origin()
        lease.close()


def test_visible_or_non_isolated_requests_bypass_the_shared_process(launches) -> None:
    with shared_origin_session():
        visible = connect_origin(visible=True)
        assert not isinstance(visible, operations._LeasedOriginOperations)
    assert len(launches["apps"]) == 1


def test_origin_slot_limit_blocks_extra_launches(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("win32event")
    import uuid

    monkeypatch.setattr(operations, "_SYNC_HANDLES", {})
    monkeypatch.setattr(operations, "_ORIGIN_SLOT_SEMAPHORE_NAME", rf"Local\rdop-test-{uuid.uuid4().hex}")
    monkeypatch.setattr(operations, "ORIGIN_SLOT_WAIT_SECONDS", 0.05)
    monkeypatch.setenv("RESEARCH_PIPELINE_MAX_ORIGIN", "2")

    first = operations._acquire_origin_slot()
    second = operations._acquire_origin_slot()
    with pytest.raises(RuntimeError, match="at most 2 task-owned Origin"):
        operations._acquire_origin_slot()
    first()
    first()  # releasing twice is harmless
    third = operations._acquire_origin_slot()
    second()
    third()


def test_requested_origin_limit_is_never_raised_above_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESEARCH_PIPELINE_MAX_ORIGIN", "12")
    assert operations._max_concurrent_origin_instances() == operations.ORIGIN_MAX_CONCURRENT_INSTANCES
    monkeypatch.setenv("RESEARCH_PIPELINE_MAX_ORIGIN", "0")
    assert operations._max_concurrent_origin_instances() == 1


def test_auto_origin_workers_follow_modelled_optimum() -> None:
    expected = {1: 1, 2: 1, 3: 2, 4: 2, 6: 3, 10: 4, 20: 5, 100: 5}
    assert {count: operations.auto_origin_workers(count) for count in expected} == expected


def test_external_origin_launch_tracks_only_new_pids_alongside_preexisting(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext

    snapshots = iter([{9001}, {9001, 5151}, {9001}])
    monkeypatch.setattr(operations, "origin_process_ids", lambda: next(snapshots))
    monkeypatch.setattr(operations, "_origin_launch_lock", lambda: nullcontext())
    released: list[bool] = []
    monkeypatch.setattr(operations, "_acquire_origin_slot", lambda: (lambda: released.append(True)))
    terminated: list[set[int]] = []
    monkeypatch.setattr(
        operations,
        "_terminate_owned_origin_processes",
        lambda pids: terminated.append(set(pids)) or {"ok": True, "failures": []},
    )

    launch = operations.ExternalOriginLaunch()
    with launch.window(timeout_seconds=0.1):
        pass
    assert launch.baseline_pids == {9001}
    assert launch.owned_pids == {5151}
    assert launch.ambiguous is False

    summary = launch.finish(timeout_seconds=0.01)
    assert summary["exited"] is True
    assert summary["owned_pids"] == [5151]
    assert terminated == []
    assert released == [True]


def test_external_origin_launch_terminates_only_unambiguous_leftover_and_releases_slot_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import nullcontext

    monkeypatch.setattr(operations, "_origin_launch_lock", lambda: nullcontext())
    released: list[bool] = []
    monkeypatch.setattr(operations, "_acquire_origin_slot", lambda: (lambda: released.append(True)))

    # 1. Single owned PID left running -> terminates only owned PID, never 9001
    monkeypatch.setattr(operations, "ORIGIN_PROCESS_POLL_SECONDS", 0.001)
    snapshots = iter([{9001}, {9001, 5151}, {9001, 5151}])
    monkeypatch.setattr(operations, "origin_process_ids", lambda: next(snapshots, {9001, 5151}))
    terminated: list[set[int]] = []
    monkeypatch.setattr(
        operations,
        "_terminate_owned_origin_processes",
        lambda pids: terminated.append(set(pids)) or {"ok": True, "failures": []},
    )
    launch = operations.ExternalOriginLaunch()
    with launch.window(timeout_seconds=0.05):
        pass
    summary = launch.finish(timeout_seconds=0.005)
    assert summary["exited"] is False
    assert summary["remaining_pids"] == [5151]
    assert terminated == [{5151}]

    # 2. Ambiguous launch (two PIDs appeared) -> skips forced termination
    snapshots_ambig = iter([{9001}, {9001, 5151, 5152}, {9001, 5151, 5152}])
    monkeypatch.setattr(operations, "origin_process_ids", lambda: next(snapshots_ambig, {9001, 5151, 5152}))
    terminated.clear()
    launch_ambig = operations.ExternalOriginLaunch()
    with launch_ambig.window(timeout_seconds=0.05):
        pass
    assert launch_ambig.ambiguous is True
    summary_ambig = launch_ambig.finish(timeout_seconds=0.005)
    assert summary_ambig["exited"] is False
    assert "skipped" in str(summary_ambig["termination"])
    assert terminated == []

    # 3. Exception inside window -> slot is still released
    monkeypatch.setattr(operations, "origin_process_ids", lambda: {9001})
    launch_err = operations.ExternalOriginLaunch()
    with pytest.raises(RuntimeError, match="boom"):
        with launch_err.window(timeout_seconds=0.05):
            raise RuntimeError("boom")
    assert len(released) == 3


def test_unmocked_origin_launch_is_blocked_by_test_guardrail(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext

    monkeypatch.setattr(operations, "_origin_launch_lock", lambda: nullcontext())
    monkeypatch.setattr(operations, "_acquire_origin_slot", lambda: (lambda: None))
    monkeypatch.setattr(operations, "origin_process_ids", lambda: set())
    with pytest.raises(RuntimeError, match="while Origin is disabled for tests"):
        connect_origin(entrypoint="Origin.Application", isolated=True, visible=False)

    import importlib
    with pytest.raises(RuntimeError, match="real originpro while Origin is disabled"):
        importlib.import_module("originpro")


def test_external_launch_never_claims_an_origin_the_user_opens_meanwhile(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext

    # The user's desktop Origin (7001) appears before the helper's COM Origin (5151).
    snapshots = iter([{9001}, {9001, 7001}, {9001, 7001}, {9001, 7001, 5151}])
    monkeypatch.setattr(operations, "origin_process_ids", lambda: next(snapshots, {9001, 7001, 5151}))
    monkeypatch.setattr(operations, "origin_launch_kind", lambda pid: "desktop" if pid == 7001 else "automation")
    monkeypatch.setattr(operations, "ORIGIN_PROCESS_POLL_SECONDS", 0.001)
    monkeypatch.setattr(operations, "_origin_launch_lock", lambda: nullcontext())
    monkeypatch.setattr(operations, "_acquire_origin_slot", lambda: (lambda: None))
    terminated: list[set[int]] = []
    monkeypatch.setattr(
        operations,
        "_terminate_owned_origin_processes",
        lambda pids: terminated.append(set(pids)) or {"ok": True, "failures": []},
    )

    launch = operations.ExternalOriginLaunch()
    with launch.window(timeout_seconds=1.0):
        pass
    assert launch.owned_pids == {5151}
    assert launch.ambiguous is False
    launch.finish(timeout_seconds=0.005)
    assert terminated == [{5151}]


def test_external_launch_keeps_an_origin_started_before_the_body_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext

    monkeypatch.setattr(operations, "origin_process_ids", lambda: next(snapshots, {9001, 5151}))
    snapshots = iter([{9001}])
    monkeypatch.setattr(operations, "ORIGIN_PROCESS_POLL_SECONDS", 0.001)
    monkeypatch.setattr(operations, "_origin_launch_lock", lambda: nullcontext())
    released: list[bool] = []
    monkeypatch.setattr(operations, "_acquire_origin_slot", lambda: (lambda: released.append(True)))
    terminated: list[set[int]] = []
    monkeypatch.setattr(
        operations,
        "_terminate_owned_origin_processes",
        lambda pids: terminated.append(set(pids)) or {"ok": True, "failures": []},
    )

    launch = operations.ExternalOriginLaunch()
    with pytest.raises(RuntimeError, match="new project failed"):
        with launch.window(timeout_seconds=1.0):
            raise RuntimeError("new project failed")  # after Origin (5151) started
    assert launch.owned_pids == {5151}
    assert released == []  # the running Origin keeps its slot until finish()
    launch.finish(timeout_seconds=0.005)
    assert terminated == [{5151}]
    assert released == [True]


def test_ambiguous_external_launch_counts_as_exited_once_one_candidate_exits(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext

    snapshots = iter([{9001}, {9001, 5151, 5152}])
    monkeypatch.setattr(operations, "origin_process_ids", lambda: next(snapshots, {9001, 5152}))
    monkeypatch.setattr(operations, "_origin_launch_lock", lambda: nullcontext())
    monkeypatch.setattr(operations, "_acquire_origin_slot", lambda: (lambda: None))
    monkeypatch.setattr(operations, "_terminate_owned_origin_processes", lambda pids: pytest.fail("must not terminate"))

    launch = operations.ExternalOriginLaunch()
    with launch.window(timeout_seconds=0.05):
        pass
    assert launch.ambiguous is True
    summary = launch.finish(timeout_seconds=0.005)
    assert summary["exited"] is True
    assert summary["remaining_pids"] == [5152]
    assert "skipped" in str(summary["termination"])


def test_unreadable_new_origin_is_waited_for_but_never_force_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshots = iter([{9001, 6001}])
    monkeypatch.setattr(operations, "origin_process_ids", lambda: next(snapshots, {9001, 6001}))
    monkeypatch.setattr(operations, "origin_launch_kind", lambda pid: "unknown")
    owned, ambiguous = operations._wait_for_task_origin_process_ids({9001}, timeout_seconds=0.0)
    assert owned == {6001} and ambiguous is True


def test_origin_slots_are_capped_machine_wide_across_different_command_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("win32event")
    import uuid

    monkeypatch.setattr(operations, "_SYNC_HANDLES", {})
    monkeypatch.setattr(operations, "_LOCAL_SLOTS", {})
    monkeypatch.setattr(operations, "_ORIGIN_SLOT_SEMAPHORE_NAME", rf"Local\rdop-test-{uuid.uuid4().hex}")
    monkeypatch.setattr(operations, "ORIGIN_MAX_CONCURRENT_INSTANCES", 3)
    monkeypatch.setattr(operations, "ORIGIN_SLOT_WAIT_SECONDS", 0.05)

    monkeypatch.setenv("RESEARCH_PIPELINE_MAX_ORIGIN", "2")
    first = operations._acquire_origin_slot()
    second = operations._acquire_origin_slot()
    monkeypatch.setenv("RESEARCH_PIPELINE_MAX_ORIGIN", "3")  # e.g. another command's limit
    third = operations._acquire_origin_slot()
    with pytest.raises(RuntimeError, match="at most 3 task-owned Origin processes may run at once on this computer"):
        operations._acquire_origin_slot()
    for release in (first, second, third):
        release()


def test_session_summary_reports_a_failed_worker_close() -> None:
    with shared_origin_session() as session:
        session.worker_close_results.extend(
            [OperationResult(True, "closed"), OperationResult(False, "Origin close could not verify termination")]
        )
    summary = session.summary()
    assert summary["final_close_ok"] is False
    assert "could not verify" in summary["final_close_message"]
    assert summary["origin_close_count"] == 2


def test_parallel_worker_close_results_reach_the_command_session(launches) -> None:
    with shared_origin_session() as session:
        results = operations.run_origin_jobs(
            [lambda: connect_origin().close().ok, lambda: connect_origin().close().ok],
            max_workers=2,
        )
    assert results == [True, True]
    assert session.close_results == []
    # One close per worker process actually launched (a fast worker may take both jobs).
    assert len(session.worker_close_results) == len(launches["closed"]) >= 1
    assert session.summary()["final_close_ok"] is True
