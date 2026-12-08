from pathlib import Path
from unittest.mock import MagicMock

import pytest
from docker.errors import DockerException

from src.judge.models import Limits
from src.judge.sandbox import SandboxRunner
from src.judge.verdict import Verdict, verdict_from_result

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "verdicts"


@pytest.fixture
def internal_error_docker_failure(monkeypatch):
    """Simulate a judge-side Docker failure without relying on user code."""
    fake_client = MagicMock()
    fake_client.containers.create.side_effect = DockerException("simulated daemon error")
    monkeypatch.setattr("src.judge.sandbox.docker.from_env", lambda: fake_client)
    return SandboxRunner()


@pytest.fixture
def internal_error_missing_image():
    """Simulate a judge-side missing sandbox image failure."""
    return SandboxRunner(image="does-not-exist:never")


@pytest.mark.parametrize(
    ("filename", "stdin", "expected_output", "limits", "expected_verdict"),
    [
        ("accepted.py", "10 20 30\n", "60\n", Limits(), Verdict.ACCEPTED),
        ("wrong_answer.py", "", "right answer\n", Limits(), Verdict.WRONG_ANSWER),
        ("too_slow.py", "", "", Limits(time_limit=1.0), Verdict.TIME_LIMIT_EXCEEDED),
        (
            "memory_exhaustion.py",
            "",
            "",
            Limits(memory_limit="64m"),
            Verdict.MEMORY_LIMIT_EXCEEDED,
        ),
        ("runtime_error.py", "", "", Limits(), Verdict.RUNTIME_ERROR),
        ("syntax_error.py", "", "", Limits(), Verdict.COMPILE_ERROR),
        (
            "huge_output.py",
            "",
            "",
            Limits(output_cap=10),
            Verdict.OUTPUT_LIMIT_EXCEEDED,
        ),
    ],
)
def test_verdict_fixture(
    filename: str,
    stdin: str,
    expected_output: str,
    limits: Limits,
    expected_verdict: Verdict,
):
    code = (FIXTURES_DIR / filename).read_text(encoding="utf-8")
    runner = SandboxRunner()
    result = runner.run(code, stdin=stdin, limits=limits)
    assert verdict_from_result(result, expected_output) == expected_verdict


def test_internal_error_docker_failure_fixture(internal_error_docker_failure):
    result = internal_error_docker_failure.run("print('hello')")
    assert verdict_from_result(result, "hello") == Verdict.INTERNAL_ERROR


def test_internal_error_missing_image_fixture(internal_error_missing_image):
    result = internal_error_missing_image.run("print('hello')")
    assert verdict_from_result(result, "hello") == Verdict.INTERNAL_ERROR
