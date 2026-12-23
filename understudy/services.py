"""Run PostgreSQL and Odoo locally, entirely inside ./runtime.

    python -m understudy.services start | stop | status
"""

from __future__ import annotations

import json
import os
import re
import secrets as _secrets
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import psycopg2
from psycopg2 import sql

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "runtime"
PG_BIN = RUNTIME / "pg_new" / "pgsql" / "bin"
PG_DATA = RUNTIME / "pgdata"
PG_PORT = 5433
ODOO_BIN = RUNTIME / "odoo" / "odoo-bin"
ODOO_CONF = RUNTIME / "odoo.conf"
ODOO_PID = RUNTIME / "odoo.pid"
ODOO_LOG = RUNTIME / "odoo.log"
ODOO_PORT = 8069
ODOO_URL = f"http://127.0.0.1:{ODOO_PORT}"
GOLDEN = "golden"
GOLDEN_HARD = "golden_hard"

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,50}$")


def passwords() -> dict[str, str]:
    """Random local passwords, created on first use."""
    path = RUNTIME / "secrets.json"
    if not path.exists():
        values = {k: _secrets.token_urlsafe(18) for k in ("db", "admin", "agent")}
        path.write_text(json.dumps(values), encoding="utf-8")
    return json.loads(path.read_text(encoding="utf-8"))


def _env() -> dict[str, str]:
    tmp = RUNTIME / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    return {**os.environ, "TMP": str(tmp), "TEMP": str(tmp), "PYTHONUTF8": "1"}


def _pg(*args: str, check: bool = True) -> int:
    # Output goes to DEVNULL: the server inherits these handles and a pipe would never close.
    return subprocess.run(
        [str(PG_BIN / args[0]), *args[1:]],
        env=_env(),
        check=check,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ).returncode


def _pg_running() -> bool:
    return (PG_DATA / "PG_VERSION").exists() and _pg("pg_ctl", "status", "-D", str(PG_DATA), check=False) == 0


def start_postgres() -> None:
    if not (PG_DATA / "PG_VERSION").exists():
        pwfile = RUNTIME / "tmp" / "pw"
        pwfile.parent.mkdir(parents=True, exist_ok=True)
        pwfile.write_text(passwords()["db"], encoding="utf-8")
        try:
            _pg("initdb", "-D", str(PG_DATA), "-U", "odoo", "-A", "scram-sha-256",
                f"--pwfile={pwfile}", "-E", "UTF8", "--locale=C")
        finally:
            pwfile.unlink()
        # Every database here can be rebuilt, so trade durability for speed and memory.
        with (PG_DATA / "postgresql.conf").open("a", encoding="utf-8") as conf:
            conf.write(
                f"\nlisten_addresses = '127.0.0.1'\nport = {PG_PORT}\nmax_connections = 40\n"
                "shared_buffers = 64MB\nfsync = off\nfull_page_writes = off\n"
                "synchronous_commit = off\n"
            )
    if not _pg_running():
        _pg("pg_ctl", "start", "-w", "-D", str(PG_DATA), "-l", str(RUNTIME / "postgres.log"))


def write_odoo_conf() -> None:
    addons = [RUNTIME / "odoo" / "addons", RUNTIME / "odoo" / "odoo" / "addons"]
    ODOO_CONF.write_text(
        "[options]\n"
        f"addons_path = {','.join(str(a) for a in addons)}\n"
        f"data_dir = {RUNTIME / 'odoo-data'}\n"
        f"db_host = 127.0.0.1\ndb_port = {PG_PORT}\ndb_user = odoo\n"
        f"db_password = {passwords()['db']}\n"
        f"admin_passwd = {passwords()['admin']}\n"
        f"http_interface = 127.0.0.1\nhttp_port = {ODOO_PORT}\n"
        "db_maxconn = 12\nmax_cron_threads = 0\nlist_db = False\nwithout_demo = True\n",
        encoding="utf-8",
    )


def odoo_command(*args: str) -> list[str]:
    return [sys.executable, str(ODOO_BIN), *args]


def _odoo_up() -> bool:
    try:
        with urllib.request.urlopen(f"{ODOO_URL}/web/health", timeout=3) as response:
            return response.status == 200
    except OSError:
        return False


def start_odoo(timeout: float = 90) -> None:
    if _odoo_up():
        return
    write_odoo_conf()
    with ODOO_LOG.open("ab") as log:
        process = subprocess.Popen(
            odoo_command("-c", str(ODOO_CONF)),
            env=_env(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    ODOO_PID.write_text(str(process.pid), encoding="utf-8")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _odoo_up():
            return
        if process.poll() is not None:
            raise RuntimeError(f"Odoo exited with code {process.returncode}; see {ODOO_LOG}")
        time.sleep(0.5)
    raise TimeoutError(f"Odoo did not answer within {timeout:.0f}s; see {ODOO_LOG}")


def stop_odoo() -> None:
    if not ODOO_PID.exists():
        return
    pid = ODOO_PID.read_text(encoding="utf-8").strip()
    # Only stop the process if it is still our Odoo; Windows reuses process ids.
    query = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"],
        capture_output=True, text=True,
    )
    if str(ODOO_BIN).lower() in query.stdout.lower():
        subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True)
    ODOO_PID.unlink()


def stop_postgres() -> None:
    if _pg_running():
        _pg("pg_ctl", "stop", "-m", "fast", "-w", "-D", str(PG_DATA))


def start() -> None:
    start_postgres()
    start_odoo()


def stop() -> None:
    stop_odoo()
    stop_postgres()


def status() -> dict[str, bool]:
    return {"postgres": _pg_running(), "odoo": _odoo_up()}


def _admin_sql(*statements: sql.Composable) -> None:
    connection = psycopg2.connect(
        host="127.0.0.1", port=PG_PORT, user="odoo", password=passwords()["db"], dbname="postgres"
    )
    try:
        connection.autocommit = True
        with connection.cursor() as cursor:
            for statement in statements:
                cursor.execute(statement)
    finally:
        connection.close()


def _check_name(name: str) -> None:
    if not _NAME.match(name):
        raise ValueError(f"invalid database name: {name!r}")


def _disconnect(name: str) -> sql.Composable:
    return sql.SQL(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        "WHERE datname = {} AND pid <> pg_backend_pid()"
    ).format(sql.Literal(name))


def drop(name: str) -> None:
    _check_name(name)
    _admin_sql(
        _disconnect(name),
        sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)),
    )


def clone(name: str, source: str = GOLDEN) -> None:
    """Create `name` as an exact copy of `source`, replacing any previous copy."""
    _check_name(source)
    if name in (GOLDEN, GOLDEN_HARD):
        raise ValueError("a golden database must not be overwritten by a clone")
    drop(name)
    _admin_sql(
        _disconnect(source),
        sql.SQL("CREATE DATABASE {} TEMPLATE {} STRATEGY FILE_COPY").format(
            sql.Identifier(name), sql.Identifier(source)
        ),
    )


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    if command not in {"start", "stop", "status"}:
        sys.exit(__doc__)
    if command != "status":
        globals()[command]()
    print(json.dumps(status()))
