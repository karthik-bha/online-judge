from pathlib import Path

from src.judge.models import (
    STATUS_MEMORY_EXCEEDED,
    STATUS_RUNTIME_ERROR,
    STATUS_TIMEOUT,
    Limits,
)
from src.judge.sandbox import SandboxRunner

SECURITY_DIR = Path(__file__).parent / "fixtures" / "security"


def _run_security_fixture(filename: str, limits: Limits | None = None):
    code = (SECURITY_DIR / filename).read_text(encoding="utf-8")
    runner = SandboxRunner()
    return runner.run(code, limits=limits or Limits(time_limit=2.0, memory_limit="64m"))


def test_security_filesystem_readonly():
    result = _run_security_fixture("filesystem_access.py")
    assert result.status == STATUS_RUNTIME_ERROR
    assert result.exit_code != 0
    assert result.cleanup_error is None
    assert "Read-only file system" in result.stderr or "PermissionError" in result.stderr


def test_security_network_isolated():
    result = _run_security_fixture("network_access.py")
    assert result.timed_out is False
    assert result.status == STATUS_RUNTIME_ERROR
    assert result.exit_code != 0
    assert result.cleanup_error is None
    assert "Network is unreachable" in result.stderr or "OSError" in result.stderr


def test_security_fork_bomb_contained():
    result = _run_security_fixture("fork_bomb.py")
    assert result.status in (STATUS_RUNTIME_ERROR, STATUS_TIMEOUT)
    assert result.exit_code != 0
    assert result.cleanup_error is None


def test_security_memory_exhaustion_contained():
    result = _run_security_fixture(
        "memory_exhaustion.py",
        limits=Limits(time_limit=5.0, memory_limit="64m"),
    )
    assert result.status == STATUS_MEMORY_EXCEEDED
    assert result.exit_code == 137 or result.oom_killed is True
    assert result.cleanup_error is None


def test_security_output_flood_capped():
    limits = Limits(time_limit=5.0, memory_limit="64m", output_cap=64 * 1024)
    result = _run_security_fixture("output_flood.py", limits=limits)
    assert result.output_truncated is True
    assert len(result.stdout) == limits.output_cap
    assert result.cleanup_error is None


def test_security_tmpfs_exhaustion_contained():
    # Use memory_limit="256m" so tmpfs (size=64m) hits ENOSPC before cgroup OOM.
    result = _run_security_fixture(
        "tmpfs_exhaustion.py",
        limits=Limits(time_limit=5.0, memory_limit="256m"),
    )
    assert result.status == STATUS_RUNTIME_ERROR
    assert result.exit_code != 0
    assert result.cleanup_error is None
    assert "No space left on device" in result.stderr or "OSError" in result.stderr


def test_security_process_abuse_contained():
    result = _run_security_fixture("process_abuse.py")
    assert result.status == STATUS_RUNTIME_ERROR
    assert result.exit_code != 0
    assert result.cleanup_error is None
    assert "PermissionError" in result.stderr
