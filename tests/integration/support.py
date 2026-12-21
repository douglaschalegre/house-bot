"""PostgreSQL and credentials confined to one disposable integration run."""

import asyncio
import json
import os
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

CURRENT = datetime.now(timezone(timedelta(hours=-3)))
TARGET = Path(
    os.environ.get("CARGO_TARGET_DIR", Path(__file__).resolve().parents[2] / "target")
)
REPLAY = (TARGET / "debug/examples/replay").resolve()


@contextmanager
def cluster():
    env = {
        k: v
        for k, v in os.environ.items()
        if k in ("PATH", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH")
    }
    env["LC_ALL"] = "C"
    with tempfile.TemporaryDirectory(prefix="hb-", dir="/tmp") as socket:
        data = f"{socket}/data"
        ctl = ["pg_ctl", "-D", data, "-w"]

        def run(*args):
            return subprocess.check_output(args, env=env, text=True).strip()

        def sql(statement):
            return run(
                "psql",
                "-XAt",
                "-v",
                "ON_ERROR_STOP=1",
                "-h",
                socket,
                "-U",
                "integration",
                "-d",
                "postgres",
                "-c",
                statement,
            )

        run("initdb", "-D", data, "-A", "trust", "-U", "integration", "-E", "UTF8")
        run(
            *ctl,
            "-l",
            f"{socket}/postgres.log",
            "-o",
            f"-c listen_addresses='' -k {socket} -c shared_buffers=16MB",
            "start",
        )
        try:
            sql(f"""
                CREATE SCHEMA dindin;
                CREATE TABLE dindin.finance_snapshots (
                    month text, year text, summary_rows text, detail_rows text,
                    synced_at text, PRIMARY KEY (month, year));
                INSERT INTO dindin.finance_snapshots VALUES
                    ('{CURRENT:%m}', '{CURRENT:%y}', '[["4000"],["2000"],["6000"]]',
                     '[["Café","12,34","Pix"]]', '2024-03-01T02:30:00Z'),
                    ('03','24','[["3000"],["2000"],["5000"]]','[]','2024-03-01T02:30:00Z');
            """)
            yield socket, sql
        finally:
            run(*ctl, "-m", "fast", "stop")


async def expect(proc, value):
    line = await asyncio.wait_for(proc.stdout.readline(), timeout=90)
    if line.decode().strip() != value:
        raise RuntimeError(f"Expected {value!r}, got {line!r}")


def replay_env(port, socket):
    # Each replay signs with a disposable key. The test never opens credentials.json.
    key = subprocess.check_output(
        ["openssl", "genrsa", "2048"], stderr=subprocess.DEVNULL
    )
    credentials = Path(socket) / "offline.json"
    credentials.write_text(
        json.dumps(
            {"client_email": "offline@example.invalid", "private_key": key.decode()}
        )
    )
    return {
        "DATABASE_URL": f"postgresql://integration@/postgres?host={socket}&sslmode=disable",
        "GOOGLE_CREDENTIALS_PATH": str(credentials),
        "DISCORD_TOKEN": "offline",
        "OPENAI_API_KEY": "offline",
        "DINDIN_URL": f"http://127.0.0.1:{port}",
        "DINDIN_SYNC_TOKEN": "offline",
        "DINDIN_MCP_TOKEN": "read-only",
        "DISCORD_DOUGLAS_ID": "20",
        "DISCORD_LUANA_ID": "21",
    }
