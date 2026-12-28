from datetime import UTC, datetime, timedelta
from typing import cast
from unittest.mock import MagicMock

from docker.errors import APIError, NotFound
from docker.models.containers import Container

from src.judge.models import STATUS_SYSTEM_ERROR, Limits
from src.judge.sandbox import (
    JUDGE_CONTAINER_LABEL_FILTERS,
    JUDGE_CONTAINER_LABELS,
    SandboxRunner,
)


class _EmptyStream:
    def __iter__(self):
        return iter([])

    def close(self):
        pass


def _mock_runner(monkeypatch) -> tuple[SandboxRunner, MagicMock, MagicMock]:
    fake_container = MagicMock()
    fake_container.short_id = "abc123def456"
    fake_container.attrs = {"State": {"OOMKilled": False}}
    fake_container.wait.return_value = {"StatusCode": 0}
    fake_container.logs.side_effect = lambda **_: _EmptyStream()

    fake_client = MagicMock()
    fake_client.containers.create.return_value = fake_container
    monkeypatch.setattr("src.judge.sandbox.docker.from_env", lambda: fake_client)
    return SandboxRunner(), fake_client, fake_container


# --- Unit tests ---


def test_container_created_with_judge_labels(monkeypatch):
    runner, fake_client, _ = _mock_runner(monkeypatch)
    runner.run("print(1)")

    _, kwargs = fake_client.containers.create.call_args
    assert kwargs["labels"] == JUDGE_CONTAINER_LABELS


def test_cleanup_runs_after_start_failure(monkeypatch):
    runner, _, fake_container = _mock_runner(monkeypatch)
    fake_container.start.side_effect = APIError("start failed")

    result = runner.run("print(1)")

    assert result.status == STATUS_SYSTEM_ERROR
    fake_container.remove.assert_called_once_with(force=True)
    assert result.cleanup_error is None


def test_cleanup_runs_after_wait_failure(monkeypatch):
    runner, _, fake_container = _mock_runner(monkeypatch)
    fake_container.wait.side_effect = APIError("wait failed")

    result = runner.run("print(1)")

    assert result.status == STATUS_SYSTEM_ERROR
    fake_container.remove.assert_called_once_with(force=True)
    assert result.cleanup_error is None


def test_cleanup_records_error_when_remove_fails(monkeypatch):
    runner, _, fake_container = _mock_runner(monkeypatch)
    fake_container.remove.side_effect = APIError("remove failed")

    result = runner.run("print(1)")

    assert result.cleanup_error is not None
    assert "remove failed" in result.cleanup_error


def test_cleanup_ignores_not_found_on_remove(monkeypatch):
    runner, _, fake_container = _mock_runner(monkeypatch)
    fake_container.remove.side_effect = NotFound("already gone")

    result = runner.run("print(1)")

    assert result.cleanup_error is None


def test_cleanup_stale_containers_respects_max_age(monkeypatch):
    runner, fake_client, _ = _mock_runner(monkeypatch)
    now = datetime.now(UTC)

    fresh = MagicMock()
    fresh.short_id = "fresh111"
    fresh.attrs = {"Created": (now - timedelta(seconds=10)).isoformat()}

    stale = MagicMock()
    stale.short_id = "stale222"
    stale.attrs = {"Created": (now - timedelta(seconds=600)).isoformat()}

    fake_client.containers.list.return_value = [fresh, stale]

    removed = runner.cleanup_stale_containers(max_age_seconds=300.0)
    assert removed == ["stale222"]
    fresh.remove.assert_not_called()
    stale.remove.assert_called_once_with(force=True)

    # Zero max_age_seconds sweeps all labeled containers regardless of age.
    fresh.reset_mock()
    stale.reset_mock()
    removed_all = runner.cleanup_stale_containers(max_age_seconds=0.0)
    assert removed_all == ["fresh111", "stale222"]
    fresh.remove.assert_called_once_with(force=True)
    stale.remove.assert_called_once_with(force=True)


# --- Integration tests ---


def test_integration_no_stray_containers_after_runs():
    runner = SandboxRunner()
    runner.cleanup_stale_containers(max_age_seconds=0.0)

    runner.run("print('ok')")
    runner.run("while True: pass", limits=Limits(time_limit=1.0))
    runner.run("1 / 0")

    stray = runner.client.containers.list(
        all=True,
        filters={"label": JUDGE_CONTAINER_LABEL_FILTERS},
    )
    assert stray == []


def test_integration_cleanup_stale_containers_sweeps_abandoned():
    runner = SandboxRunner()
    runner.cleanup_stale_containers(max_age_seconds=0.0)

    abandoned = cast(
        Container,
        runner.client.containers.create(
            image=runner.image,
            command=["python", "-c", "print('abandoned')"],
            labels=JUDGE_CONTAINER_LABELS,
        ),
    )
    try:
        assert runner.cleanup_stale_containers(max_age_seconds=300.0) == []
        swept = runner.cleanup_stale_containers(max_age_seconds=0.0)
        assert abandoned.short_id in swept
        remaining = runner.client.containers.list(
            all=True,
            filters={"label": JUDGE_CONTAINER_LABEL_FILTERS},
        )
        assert remaining == []
    finally:
        try:
            abandoned.remove(force=True)
        except NotFound:
            pass
