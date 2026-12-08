import pytest

from src.judge.models import (
    STATUS_MEMORY_EXCEEDED,
    STATUS_RUNTIME_ERROR,
    STATUS_SUCCESS,
    STATUS_SYSTEM_ERROR,
    STATUS_TIMEOUT,
    Limits,
    SandboxResult,
)
from src.judge.sandbox import SandboxRunner
from src.judge.verdict import Verdict, _normalize, verdict_from_result


def _make_result(**overrides) -> SandboxResult:
    defaults = {
        "status": STATUS_SUCCESS,
        "exit_code": 0,
        "stdout": "",
        "stderr": "",
        "execution_time": 0.05,
        "timed_out": False,
        "output_truncated": False,
        "oom_killed": False,
        "cleanup_error": None,
    }
    defaults.update(overrides)
    return SandboxResult(**defaults)


# --- Unit tests ---


def test_verdict_accepted():
    res = _make_result(stdout="42\n")
    assert verdict_from_result(res, "42") == Verdict.ACCEPTED


def test_verdict_wrong_answer():
    res = _make_result(stdout="41\n")
    assert verdict_from_result(res, "42") == Verdict.WRONG_ANSWER


def test_verdict_ignores_trailing_whitespace_only():
    res = _make_result(stdout="1 2  \r\n3\t\n\n")
    assert verdict_from_result(res, "1 2\n3") == Verdict.ACCEPTED


def test_verdict_preserves_leading_whitespace():
    res = _make_result(stdout=" 42\n")
    assert verdict_from_result(res, "42") == Verdict.WRONG_ANSWER


def test_normalize_empty_and_whitespace_only():
    assert _normalize("") == ""
    assert _normalize("   \n\t\n") == ""


def test_verdict_time_limit_exceeded():
    res = _make_result(status=STATUS_TIMEOUT, exit_code=-9, timed_out=True)
    assert verdict_from_result(res, "") == Verdict.TIME_LIMIT_EXCEEDED


@pytest.mark.parametrize(
    "overrides",
    [
        {"oom_killed": True, "exit_code": 137, "status": STATUS_MEMORY_EXCEEDED},
        {"oom_killed": False, "exit_code": 137, "status": STATUS_MEMORY_EXCEEDED},
    ],
)
def test_verdict_memory_limit_exceeded(overrides):
    res = _make_result(**overrides)
    assert verdict_from_result(res, "") == Verdict.MEMORY_LIMIT_EXCEEDED


def test_verdict_runtime_error():
    res = _make_result(
        status=STATUS_RUNTIME_ERROR,
        exit_code=1,
        stderr="ZeroDivisionError: division by zero\n",
    )
    assert verdict_from_result(res, "") == Verdict.RUNTIME_ERROR


@pytest.mark.parametrize(
    "stderr",
    [
        "  File \"<string>\", line 1\n    def f(:\n          ^\nSyntaxError: invalid syntax\n",
        "IndentationError: expected an indented block\n",
        "TabError: inconsistent use of tabs and spaces in indentation\n",
    ],
)
def test_verdict_compile_error_from_stderr(stderr):
    res = _make_result(status=STATUS_RUNTIME_ERROR, exit_code=1, stderr=stderr)
    assert verdict_from_result(res, "") == Verdict.COMPILE_ERROR


def test_verdict_compile_error_explicit_flag():
    res = _make_result(status=STATUS_SUCCESS, exit_code=0)
    assert verdict_from_result(res, "", syntax_error=True) == Verdict.COMPILE_ERROR


def test_verdict_output_limit_exceeded():
    res = _make_result(stdout="a" * 100, output_truncated=True)
    assert verdict_from_result(res, "a" * 100) == Verdict.OUTPUT_LIMIT_EXCEEDED


def test_verdict_internal_error_takes_precedence():
    res = _make_result(
        status=STATUS_SYSTEM_ERROR,
        exit_code=-1,
        timed_out=True,
        output_truncated=True,
        oom_killed=True,
    )
    assert verdict_from_result(res, "", syntax_error=True) == Verdict.INTERNAL_ERROR


def test_verdict_precedence_output_over_timeout_and_oom():
    res = _make_result(
        status=STATUS_TIMEOUT,
        exit_code=-9,
        timed_out=True,
        output_truncated=True,
        oom_killed=True,
    )
    assert verdict_from_result(res, "") == Verdict.OUTPUT_LIMIT_EXCEEDED


# --- Integration tests with SandboxRunner ---


def test_integration_verdict_accepted():
    runner = SandboxRunner()
    res = runner.run("print(sum(map(int, input().split())))", stdin="2 3 5\n")
    assert verdict_from_result(res, "10\n") == Verdict.ACCEPTED


def test_integration_verdict_wrong_answer():
    runner = SandboxRunner()
    res = runner.run("print(99)")
    assert verdict_from_result(res, "100") == Verdict.WRONG_ANSWER


def test_integration_verdict_compile_error():
    runner = SandboxRunner()
    res = runner.run("def broken(:")
    assert verdict_from_result(res, "") == Verdict.COMPILE_ERROR


def test_integration_verdict_runtime_error():
    runner = SandboxRunner()
    res = runner.run("print(1 / 0)")
    assert verdict_from_result(res, "") == Verdict.RUNTIME_ERROR


def test_integration_verdict_tle():
    runner = SandboxRunner()
    res = runner.run("while True: pass", limits=Limits(time_limit=1.0))
    assert verdict_from_result(res, "") == Verdict.TIME_LIMIT_EXCEEDED


def test_integration_verdict_mle():
    runner = SandboxRunner()
    res = runner.run(
        "a = ' ' * (200 * 1024 * 1024)",
        limits=Limits(memory_limit="64m"),
    )
    assert verdict_from_result(res, "") == Verdict.MEMORY_LIMIT_EXCEEDED


def test_integration_verdict_ole():
    runner = SandboxRunner()
    res = runner.run("print('x' * 100)", limits=Limits(output_cap=10))
    assert verdict_from_result(res, "") == Verdict.OUTPUT_LIMIT_EXCEEDED


def test_integration_verdict_internal_error():
    runner = SandboxRunner(image="does-not-exist:never")
    res = runner.run("print(1)")
    assert verdict_from_result(res, "") == Verdict.INTERNAL_ERROR

