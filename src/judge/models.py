from dataclasses import dataclass

STATUS_SUCCESS = "SUCCESS"
STATUS_TIMEOUT = "TIMEOUT"
STATUS_MEMORY_EXCEEDED = "MEMORY_LIMIT_EXCEEDED"
STATUS_RUNTIME_ERROR = "RUNTIME_ERROR"
STATUS_SYSTEM_ERROR = "SYSTEM_ERROR"
OUTPUT_CAP = 1 * 1024 * 1024


@dataclass(frozen=True)
class Limits:
    time_limit: float = 2.0
    memory_limit: str = "128m"
    output_cap: int = OUTPUT_CAP


DEFAULT_LIMITS = Limits()


@dataclass
class SandboxResult:
    status: str
    exit_code: int
    stdout: str
    stderr: str
    execution_time: float
    timed_out: bool
    output_truncated: bool
    oom_killed: bool = False
    cleanup_error: str | None = None