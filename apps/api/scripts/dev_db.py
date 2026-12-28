"""A throwaway PostgreSQL cluster for local development and tests, with no Docker.

From ``apps/api``::

    uv run python scripts/dev_db.py start    # creates .data/pg on first run, prints the URL
    uv run python scripts/dev_db.py stop
    uv run python scripts/dev_db.py url

It runs the PostgreSQL binaries already on the machine (``initdb``, ``pg_ctl``) as
the current user, on a free port chosen by the operating system, with trust
authentication bound to 127.0.0.1. It never touches a system PostgreSQL service.
"""

import argparse
import shutil
import socket
import subprocess
import sys
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1] / ".data" / "pg"
WINDOWS_BIN = Path(r"C:\Program Files\PostgreSQL\18\bin")
USER = "switchboard"
DATABASES = ("switchboard", "switchboard_test")
# The concurrency tests hold 200 connections open at once.
MAX_CONNECTIONS = 300


def _bin(name: str) -> str:
    candidate = WINDOWS_BIN / f"{name}.exe"
    if candidate.exists():
        return str(candidate)
    found = shutil.which(name)
    if found is None:
        raise SystemExit(
            f"{name} not found. Install PostgreSQL 18, or point "
            "SWITCHBOARD_TEST_DATABASE_URL at a server you are happy to have written to."
        )
    return found


def _run(*args: str) -> None:
    # Output goes nowhere: a started server inherits these handles and would hold
    # the caller's pipe open (on Windows the command then never returns).
    subprocess.run(  # noqa: S603 - fixed binaries, our own arguments
        args,
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _running() -> bool:
    status = subprocess.run(  # noqa: S603
        [_bin("pg_ctl"), "status", "-D", str(DATA_DIR)], capture_output=True, check=False
    )
    return status.returncode == 0


def _port() -> int:
    """The running server records its port on the fourth line of its pid file."""
    return int((DATA_DIR / "postmaster.pid").read_text(encoding="utf-8").splitlines()[3])


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _start_server() -> None:
    """Start detached, so the server outlives the shell or job that ran this script."""
    options = (
        f"-p {_free_port()} -c listen_addresses=127.0.0.1 -c max_connections={MAX_CONNECTIONS}"
    )
    args = [
        _bin("pg_ctl"), "start", "-w", "-D", str(DATA_DIR),
        "-l", str(DATA_DIR.parent / "pg.log"), "-o", options,
    ]  # fmt: skip
    if sys.platform != "win32":
        _run(*args)
        return
    detached = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    for flags in (detached | subprocess.CREATE_BREAKAWAY_FROM_JOB, detached):
        try:
            subprocess.run(  # noqa: S603
                args, check=True, creationflags=flags, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )  # fmt: skip
        except OSError:  # the caller's job may forbid breaking away
            continue
        return
    raise SystemExit("could not start PostgreSQL")


def _psql(sql: str) -> str:
    result = subprocess.run(  # noqa: S603
        [_bin("psql"), "-h", "127.0.0.1", "-p", str(_port()), "-U", USER, "-d", "postgres",
         "-tAc", sql],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return result.stdout.strip()


def url(database: str = DATABASES[0]) -> str:
    return f"postgresql+asyncpg://{USER}@127.0.0.1:{_port()}/{database}"


def start() -> None:
    if not (DATA_DIR / "PG_VERSION").exists():
        DATA_DIR.parent.mkdir(parents=True, exist_ok=True)
        _run(
            _bin("initdb"), "-D", str(DATA_DIR), "-U", USER,
            "--auth=trust", "--encoding=UTF8", "--no-locale",
        )  # fmt: skip
    if not _running():
        _start_server()
    existing = _psql("SELECT datname FROM pg_database").split()
    for name in DATABASES:
        if name not in existing:
            _psql(f"CREATE DATABASE {name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local PostgreSQL for development")
    parser.add_argument("action", choices=["start", "stop", "url"])
    action = parser.parse_args(argv).action
    if action == "stop":
        _run(_bin("pg_ctl"), "stop", "-D", str(DATA_DIR), "-m", "fast")
        return 0
    if action == "start":
        start()
    print(url())
    return 0


if __name__ == "__main__":
    sys.exit(main())
