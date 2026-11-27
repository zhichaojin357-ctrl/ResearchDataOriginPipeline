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
