from enum import Enum

from .models import (
    STATUS_MEMORY_EXCEEDED,
    STATUS_SYSTEM_ERROR,
    SandboxResult,
)

_SYNTAX_ERROR_MARKERS = ("SyntaxError:", "IndentationError:", "TabError:")


class Verdict(str, Enum):
    ACCEPTED = "accepted"
    WRONG_ANSWER = "wrong_answer"
    TIME_LIMIT_EXCEEDED = "time_limit_exceeded"
    MEMORY_LIMIT_EXCEEDED = "memory_limit_exceeded"
    RUNTIME_ERROR = "runtime_error"
    COMPILE_ERROR = "compile_error"
    OUTPUT_LIMIT_EXCEEDED = "output_limit_exceeded"
    INTERNAL_ERROR = "internal_error"


# ignores trailing whitespace only
def _normalize(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.rstrip().splitlines())


def _is_compile_error(result: SandboxResult) -> bool:
    """Detect Python syntax/indentation errors from container stderr."""
    if result.exit_code == 0 or result.timed_out or result.output_truncated:
        return False
    return any(marker in result.stderr for marker in _SYNTAX_ERROR_MARKERS)


def verdict_from_result(
    result: SandboxResult,
    expected_output: str,
    *,
    syntax_error: bool = False,
) -> Verdict:
    """Map a SandboxResult and expected output to a Judge Verdict."""
    if result.status == STATUS_SYSTEM_ERROR:
        return Verdict.INTERNAL_ERROR
    if syntax_error or _is_compile_error(result):
        return Verdict.COMPILE_ERROR
    if result.output_truncated:
        return Verdict.OUTPUT_LIMIT_EXCEEDED
    if result.timed_out:
        return Verdict.TIME_LIMIT_EXCEEDED
    if result.oom_killed or result.status == STATUS_MEMORY_EXCEEDED:
        return Verdict.MEMORY_LIMIT_EXCEEDED
    if result.exit_code != 0:
        return Verdict.RUNTIME_ERROR
    if _normalize(result.stdout) != _normalize(expected_output):
        return Verdict.WRONG_ANSWER

    return Verdict.ACCEPTED


