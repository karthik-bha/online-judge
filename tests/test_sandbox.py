from src.judge.models import (
    STATUS_MEMORY_EXCEEDED,
    STATUS_RUNTIME_ERROR,
    STATUS_SUCCESS,
    STATUS_SYSTEM_ERROR,
    STATUS_TIMEOUT,
    Limits,
)
from src.judge.sandbox import (
    SandboxRunner,
    _read_capped,
)


class FakeStream:
    def __init__(self, chunks):
        self._it = iter(chunks)
        self.closed = False
    def __iter__(self):
        return self._it
    def close(self):
        self.closed = True

class FakeContainer:
    def __init__(self, chunks):
        self.stream = FakeStream(chunks)
    def logs(self, **kwargs):
        return self.stream


def test_sandbox_success():
    runner = SandboxRunner()
    result = runner.run("print('hello from sandbox')")

    assert result.status == STATUS_SUCCESS
    assert "hello from sandbox" in result.stdout
    assert result.exit_code == 0


def test_sandbox_timeout():
    runner = SandboxRunner()
    result = runner.run("while True: pass", limits=Limits(time_limit=1.0))

    assert result.status == STATUS_TIMEOUT
    assert result.timed_out is True


def test_sandbox_memory_limit():
    runner = SandboxRunner()
    # Allocating a massive string to trigger OOM / exit code 137 under 64MB limit
    code = "a = ' ' * (200 * 1024 * 1024)"
    result = runner.run(code, limits=Limits(memory_limit="64m"))

    assert result.status == STATUS_MEMORY_EXCEEDED
    assert result.exit_code == 137 or result.oom_killed is True

def test_sandbox_stdin_sum():
    runner = SandboxRunner()
    code = "print(sum(map(int, input().split())))"
    result = runner.run(code, stdin="1 2 3\n")

    assert result.status == STATUS_SUCCESS
    assert result.exit_code == 0
    assert result.stdout.strip() == "6"
    assert result.stderr == ""

def test_sandbox_empty_stdin_no_read():
    runner = SandboxRunner()
    result = runner.run("print('ok')", stdin="", limits=Limits(time_limit=2.0))

    assert result.status == STATUS_SUCCESS
    assert result.timed_out is False
    assert result.exit_code == 0
    assert result.stdout.strip() == "ok"

def test_sandbox_reads_missing_stdin_errors_not_hangs():
    runner = SandboxRunner()
    result = runner.run("input()", stdin="", limits=Limits(time_limit=2.0))

    assert result.timed_out is False
    assert result.status == STATUS_RUNTIME_ERROR
    assert result.exit_code != 0
    assert "EOFError" in result.stderr

def test_sandbox_stderr_separated_from_stdout():
    runner = SandboxRunner()
    code = "print('visible stdout')\nraise ValueError('boom on stderr')"
    result = runner.run(code)

    assert result.status == STATUS_RUNTIME_ERROR
    assert result.exit_code != 0
    assert "visible stdout" in result.stdout
    assert "boom on stderr" not in result.stdout
    assert "ValueError: boom on stderr" in result.stderr


def test_missing_image_returns_system_error():
    runner = SandboxRunner(image="does-not-exist:never")
    result = runner.run("print(1)")

    assert result.status == STATUS_SYSTEM_ERROR
    assert result.exit_code == -1
    assert result.stdout == ""
    assert result.output_truncated is False
    assert result.timed_out is False
    assert result.stderr != ""  # holds the Docker error message
    assert result.oom_killed is False

def test_under_cap():
    c = FakeContainer([b"hello"])
    text, truncated = _read_capped(c, want_stdout=True, cap=10)
    assert text == "hello" and not truncated

def test_exactly_at_cap():
    c = FakeContainer([b"a" * 10])
    text, truncated = _read_capped(c, want_stdout=True, cap=10)
    assert len(text) == 10 and not truncated

def test_one_byte_over():
    c = FakeContainer([b"a" * 11])
    text, truncated = _read_capped(c, want_stdout=True, cap=10)
    assert len(text) == 10 and truncated

def test_overflow_across_chunks_and_stops_early():
    c = FakeContainer([b"a" * 6, b"a" * 6, b"a" * 6])
    _text, truncated = _read_capped(c, want_stdout=True, cap=10)
    assert truncated and c.stream.closed

def test_custom_output_cap_is_respected():
    runner = SandboxRunner()
    result = runner.run("print('a' * 100)", limits=Limits(output_cap=10))

    assert result.output_truncated is True
    assert len(result.stdout) == 10