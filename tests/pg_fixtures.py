import asyncio
import shutil
import socket
import subprocess
import time
import uuid

import pytest

docker_available = shutil.which("docker") is not None
requires_docker = pytest.mark.skipif(not docker_available, reason="docker not available")

DDL = """
CREATE TABLE tasks (
    id uuid PRIMARY KEY,
    record_id uuid NOT NULL,
    status varchar(20) NOT NULL,
    seed integer NOT NULL,
    attempts integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL DEFAULT 3,
    token integer NOT NULL DEFAULT 0,
    lease_until timestamptz,
    worker_id varchar(255),
    run_after timestamptz,
    created_at timestamptz NOT NULL,
    started_at timestamptz,
    finished_at timestamptz
);
CREATE INDEX ix_tasks_status_created_at ON tasks (status, created_at);

CREATE TABLE task_results (
    task_id uuid PRIMARY KEY REFERENCES tasks(id),
    token integer NOT NULL,
    worker_id varchar(255) NOT NULL,
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL
);
"""


def _wait_for_tcp(host: str, port: int, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1):
                return
        except OSError as exc:
            last_error = exc
            time.sleep(0.2)
    raise TimeoutError(f"postgres did not accept TCP connections on {host}:{port}") from last_error


async def _apply_ddl_with_retry(dsn: str, timeout: float = 30.0) -> None:
    import asyncpg

    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            conn = await asyncpg.connect(dsn)
        except (OSError, Exception) as exc:  # noqa: BLE001 - broad: postgres still starting up
            last_error = exc
            await asyncio.sleep(0.3)
            continue
        try:
            await conn.execute(DDL)
            return
        finally:
            await conn.close()
    raise TimeoutError(f"postgres never became ready to accept queries: {last_error}")


@pytest.fixture(scope="module")
def real_postgres() -> str:
    """Starts a throwaway, Docker-based Postgres instance with the tasks/
    task_results schema applied, and yields its DSN. Real concurrent OS
    processes (see tests/_concurrency_helpers.py) connect to this DSN to
    exercise genuine row-locking behavior that no mock or single-event-loop
    test can reproduce."""
    container_name = f"lab4-test-pg-{uuid.uuid4().hex[:8]}"
    subprocess.run(
        [
            "docker", "run", "--rm", "-d", "--name", container_name,
            "-e", "POSTGRES_PASSWORD=test", "-e", "POSTGRES_DB=test",
            "-p", "127.0.0.1::5432", "postgres:16-alpine",
        ],
        check=True, capture_output=True,
    )
    try:
        port_output = subprocess.run(
            ["docker", "port", container_name, "5432/tcp"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        host_port = int(port_output.splitlines()[0].rsplit(":", 1)[1])
        _wait_for_tcp("127.0.0.1", host_port)

        dsn = f"postgresql://postgres:test@127.0.0.1:{host_port}/test"
        asyncio.run(_apply_ddl_with_retry(dsn))

        yield dsn
    finally:
        subprocess.run(["docker", "stop", container_name], capture_output=True)
