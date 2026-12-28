import logging
import socket
import time
from datetime import UTC, datetime
from typing import cast

import docker
from docker.errors import APIError, DockerException, NotFound
from docker.models.containers import Container
from requests.exceptions import ReadTimeout, RequestException
from urllib3.exceptions import ReadTimeoutError

from .models import (
    DEFAULT_LIMITS,
    OUTPUT_CAP,
    STATUS_MEMORY_EXCEEDED,
    STATUS_RUNTIME_ERROR,
    STATUS_SUCCESS,
    STATUS_SYSTEM_ERROR,
    STATUS_TIMEOUT,
    Limits,
    SandboxResult,
)

logger = logging.getLogger(__name__)

JUDGE_CONTAINER_LABELS = {"app": "online-judge", "role": "sandbox"}
JUDGE_CONTAINER_LABEL_FILTERS = [
    f"{k}={v}" for k, v in JUDGE_CONTAINER_LABELS.items()
]


def _parse_container_created_at(created_raw: object) -> datetime | None:
    """Parse Docker's ISO-8601 Created timestamp (including nanosecond precision)."""
    if not isinstance(created_raw, str) or not created_raw:
        return None
    ts = created_raw.strip()
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    # Truncate fractional seconds to 6 digits if Docker provides nanoseconds.
    if "." in ts:
        head, tail = ts.split(".", 1)
        frac = "".join(ch for ch in tail if ch.isdigit())[:6]
        tz_start = next((i for i, ch in enumerate(tail) if ch in "+-"), len(tail))
        tz = tail[tz_start:]
        ts = f"{head}.{frac}{tz}" if frac else f"{head}{tz}"
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)

def _read_capped(container, *, want_stdout: bool, cap: int = OUTPUT_CAP):
    # Return (text, truncated). Reads at most cap+1 bytes.

    stream = container.logs(
        stdout = want_stdout,
        stderr = not want_stdout,
        stream = True,
        follow = False
    )

    buf = bytearray()
    try:
        for chunk in stream:
            buf += chunk[:cap+1 - len(buf)]
            if len(buf) > cap:
                break
    finally:
        stream.close()

    truncated = len(buf) > cap
    return bytes(buf[:cap]).decode("utf-8", errors="replace"), truncated

def _is_wait_timeout(exc: BaseException) -> bool:
    seen: set[int] = set()
    stack: list[BaseException | None] = [exc, exc.__cause__, exc.__context__]

    while stack:
        cur = stack.pop()
        if cur is None or id(cur) in seen:
            continue
        seen.add(id(cur))

        if isinstance(cur, ReadTimeout | ReadTimeoutError | TimeoutError):
            return True
        if "timed out" in str(cur).lower():
            return True

        stack.extend([cur.__cause__, cur.__context__])

    logger.debug("Non-timeout wait error chain: %r (cause=%r, context=%r)", exc, exc.__cause__, exc.__context__)
    return False

def _shutdown_write_and_close(sock_wrapper: object)-> None:
    if sock_wrapper is None:
        return
    raw_sock= getattr(sock_wrapper, "_sock", sock_wrapper)
    if hasattr(raw_sock, "shutdown"):
        try:
            raw_sock.shutdown(socket.SHUT_WR)
        except OSError as exc:
            logger.debug("Failed to shutdown write side of stdin socket: %s", exc)
    close_fn= getattr(sock_wrapper, "close", None)
    if callable(close_fn):
        try:
            close_fn()
        except OSError as exc:
            logger.debug("Failed to close stdin socket: %s", exc)

class SandboxRunner:
    def __init__(self, image: str = "python:3.12-slim"):
        self.client = docker.from_env()
        self.image = image

    def run(
        self, 
        code: str, 
        stdin: str = "", 
        limits: Limits = DEFAULT_LIMITS
        ) -> SandboxResult:
        """
        Executes untrusted Python code inside an isolated, hardened Docker container.
        Enforces resource limits, read-only filesystems, network isolation, and hard timeout reaping.
        """
        container: Container | None = None
        stdin_sock= None
        cleanup_errors: list[str] = []
        oom = False
        start_time= time.monotonic()

        try:
            # create container with security flags
            container = cast(
                Container,
                self.client.containers.create(
                    image=self.image,
                    command=["python", "-c", code],
                    network_mode="none",
                    read_only=True,
                    mem_limit=limits.memory_limit,
                    memswap_limit=limits.memory_limit,
                    pids_limit=64,
                    cap_drop=["ALL"],
                    security_opt=["no-new-privileges"],
                    tmpfs={"/tmp": "rw,noexec,nosuid,size=64m"},
                    user="1000:1000",
                    stdin_open=True,
                    labels=JUDGE_CONTAINER_LABELS,
                ),
            )

            stdin_sock= container.attach_socket(params={"stdin":1, "stream":1})
            container.start()

            if stdin:
                raw_sock= getattr(stdin_sock, "_sock", stdin_sock)
                raw_sock.sendall(stdin.encode("utf-8"))
            
            _shutdown_write_and_close(stdin_sock)
            stdin_sock= None

            # wait for wall clock timeout 
            timed_out= False
            exit_code= -1
            try:
                result = container.wait(timeout=limits.time_limit)
                exit_code = result.get("StatusCode", -1)
            except (ReadTimeout, RequestException) as exc:
                if not _is_wait_timeout(exc):
                    raise
                timed_out = True
                try:
                    container.kill()
                except APIError as kill_exc:
                    msg = f"Failed to kill timed-out container {container.short_id}: {kill_exc}"
                    logger.warning(msg)
                    cleanup_errors.append(msg)
                exit_code = -9

            execution_time = time.monotonic() - start_time
            container.reload()
            state = (container.attrs or {}).get("State", {})
            oom = bool(state.get("OOMKilled", False))

            # collect logs 
            stdout, out_truncated = _read_capped(container, want_stdout=True, cap=limits.output_cap)
            stderr, _ = _read_capped(container, want_stdout=False, cap=limits.output_cap)
            

            # check status using correct uppercase constants
            if timed_out:
                status = STATUS_TIMEOUT
            elif exit_code == 137:
                status = STATUS_MEMORY_EXCEEDED
            elif exit_code != 0:
                status = STATUS_RUNTIME_ERROR
            else:
                status = STATUS_SUCCESS
            
        except (DockerException, RequestException, OSError) as exc:
            execution_time = time.monotonic() - start_time
            status = STATUS_SYSTEM_ERROR
            exit_code = -1
            stdout = ""
            stderr = str(exc)
            timed_out = False
            out_truncated = False

        finally:
            _shutdown_write_and_close(stdin_sock)
            if container:
                try:
                    container.remove(force=True)
                except NotFound:
                    logger.debug("Container %s already removed", container.short_id)
                except APIError as rm_exc:
                    msg = f"Failed to remove container {container.short_id}: {rm_exc}"
                    logger.warning(msg)
                    cleanup_errors.append(msg)

        return SandboxResult(
            status=status,
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            execution_time=round(execution_time, 4),
            timed_out=timed_out,
            output_truncated=out_truncated,
            cleanup_error="; ".join(cleanup_errors) if cleanup_errors else None,
            oom_killed=oom
        )

    def cleanup_stale_containers(self, max_age_seconds: float = 300.0) -> list[str]:
        """Detect and force-remove stale judge containers older than max_age_seconds."""
        removed: list[str] = []
        now = datetime.now(UTC)
        containers = cast(
            list[Container],
            self.client.containers.list(
                all=True,
                filters={"label": JUDGE_CONTAINER_LABEL_FILTERS},
            ),
        )
        for container in containers:
            if max_age_seconds > 0:
                created_at = _parse_container_created_at(
                    (container.attrs or {}).get("Created")
                )
                if created_at is not None:
                    age = (now - created_at).total_seconds()
                    if age < max_age_seconds:
                        continue
            try:
                container.remove(force=True)
                removed.append(container.short_id)
            except NotFound:
                logger.debug("Stale container %s already removed", container.short_id)
            except APIError as exc:
                logger.warning(
                    "Failed to remove stale container %s: %s",
                    container.short_id,
                    exc,
                )
        return removed