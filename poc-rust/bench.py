"""Replay the same sequential events in fresh processes and disposable clusters."""

import argparse
import asyncio
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from gateway import simulator

HERE = Path(__file__).resolve().parent
REFERENCE = HERE / "python"
sys.path.insert(0, str(REFERENCE))

from workload import check_database, cycle, prepare

REPLAY = str(HERE.parent / "target/release/examples/replay")
PROGRAMS = {
    "python": [sys.executable, str(HERE / "baseline.py")],
    "rust": [REPLAY],
}


@contextmanager
def cluster(tmpfs):
    # Ignore inherited libpq connection overrides, including PGHOSTADDR and PGSERVICE.
    for key in list(os.environ):
        if key.startswith("PG"):
            del os.environ[key]
    # The private directory is the only place accepting trust connections.
    with (
        tempfile.TemporaryDirectory(prefix="hb-", dir="/tmp") as socket,
        tempfile.TemporaryDirectory(
            prefix="pg-", dir="/dev/shm" if tmpfs else socket
        ) as data,
    ):
        env = {"PATH": os.environ["PATH"], "LC_ALL": "C"}

        def run(*args):
            subprocess.run(args, env=env, check=True, stdout=subprocess.DEVNULL)

        run(
            "initdb",
            "--no-sync",
            "-D",
            data,
            "-A",
            "trust",
            "-U",
            "bench",
            "-E",
            "UTF8",
        )
        ctl = ["pg_ctl", "-D", data, "-w"]
        run(
            *ctl,
            "-l",
            f"{socket}/postgres.log",
            "-o",
            f"-c listen_addresses='' -k {socket} -c shared_buffers=16MB",
            "start",
        )
        try:
            db = prepare(socket)
            try:
                yield socket, db
            finally:
                db.engine.dispose()
        finally:
            run(*ctl, "-m", "fast", "stop")


def resources(pid):
    if sys.platform == "darwin":
        rss, cpu = subprocess.check_output(
            ["ps", "-o", "rss=,time=", "-p", str(pid)], text=True
        ).split()
        minutes, seconds = cpu.split(":")
        return {
            "rss": int(rss) / 1024,
            "cpu_ms": (int(minutes) * 60 + float(seconds)) * 1000,
        }
    proc = Path(f"/proc/{pid}")
    ticks = (proc / "stat").read_text().split()
    cpu = sum(map(int, ticks[13:15])) * 1000 / os.sysconf("SC_CLK_TCK")
    memory = {}
    for file in ("smaps_rollup", "status"):
        for line in (proc / file).read_text().splitlines():
            name, _, value = line.partition(":")
            if name in ("Rss", "Pss", "Swap", "VmHWM"):
                memory[name] = int(value.split()[0]) / 1024
    return {
        "rss": memory["Rss"],
        "pss": memory["Pss"],
        "swap": memory["Swap"],
        "peak": memory["VmHWM"],
        "cpu_ms": cpu,
    }


async def idle(pid):
    samples = []
    for _ in range(11):
        await asyncio.sleep(0.2)
        samples.append(resources(pid))
    return {
        k: statistics.median(s[k] for s in samples)
        for k in samples[0]
        if k in ("rss", "pss", "swap")
    }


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
        "DATABASE_URL": f"postgresql://bench@/postgres?host={socket}&sslmode=disable",
        "GOOGLE_CREDENTIALS_PATH": str(credentials),
        "DISCORD_TOKEN": "offline",
        "OPENAI_API_KEY": "offline",
        "DINDIN_URL": f"http://127.0.0.1:{port}",
        "DINDIN_SYNC_TOKEN": "offline",
        "DINDIN_MCP_TOKEN": "read-only",
        "DISCORD_DOUGLAS_ID": "20",
        "DISCORD_LUANA_ID": "21",
    }


async def measure(program, cycles, tmpfs):
    with cluster(tmpfs) as (socket, db):
        async with simulator() as (gateway, port):
            env = {
                "PATH": os.environ["PATH"],
                "PYTHONPATH": str(REFERENCE),
                "OPENAI_BASE_URL": f"http://127.0.0.1:{port}",
                "TZ": "America/Sao_Paulo",
            }
            if PROGRAMS[program][0] == REPLAY:
                env.update(replay_env(port, socket))
            proc = await asyncio.create_subprocess_exec(
                *PROGRAMS[program],
                str(port),
                socket,
                cwd=socket,
                env=env,
                stdout=asyncio.subprocess.PIPE,
            )
            try:
                await expect(proc, "ready")
                if (program == "python" or "DISCORD_TOKEN" in env) and len(
                    gateway.registered
                ) != 8:
                    raise ValueError(
                        f"Unexpected command registration: {gateway.registered}"
                    )
                before = await idle(proc.pid)
                rows = []
                timings = defaultdict(list)
                for n in range(1, cycles + 2):
                    if n == 2:
                        start_cpu = resources(proc.pid)["cpu_ms"]
                    for name, event, responses in cycle(n, rows):
                        start = time.perf_counter()
                        uid = await gateway.send(event)
                        await expect(proc, uid)
                        elapsed = (time.perf_counter() - start) * 1000
                        if gateway.responses != responses:
                            raise ValueError(
                                f"{name}: {gateway.responses!r} != {responses!r}"
                            )
                        if n > 1:
                            timings[name].append(elapsed)
                end = resources(proc.pid)
                after = await idle(proc.pid)
                check_database(db, rows, cycles + 2)
                durations = [t for times in timings.values() for t in times]
                return {
                    "program": program,
                    "before": before,
                    "after": after,
                    "peak_rss": end.get("peak"),
                    "events": len(durations),
                    "cpu_ms": end["cpu_ms"] - start_cpu,
                    "total_ms": sum(durations),
                    "p50_ms": statistics.median(durations),
                    "p95_ms": statistics.quantiles(durations, n=100)[94],
                    "by_event_ms": {
                        k: statistics.median(v) for k, v in timings.items()
                    },
                }
            finally:
                if proc.returncode is None:
                    proc.terminate()
                await proc.wait()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--cycles", type=int, default=20)
    parser.add_argument(
        "--tmpfs", action="store_true", help="store PostgreSQL data in /dev/shm"
    )
    parser.add_argument(
        "--original-poc",
        action="store_true",
        help="run the original, partial Rust prototype",
    )
    args = parser.parse_args()
    if args.original_poc:
        PROGRAMS["rust"] = [str(HERE / "target/release/house-bot-poc")]
    if min(args.rounds, args.cycles) < 1:
        parser.error("rounds and cycles must be positive")
    print(
        json.dumps(
            {
                "system": platform.system(),
                "rust_binary": Path(PROGRAMS["rust"][0]).name,
                "arch": platform.machine(),
                "python": platform.python_version(),
                "cycles": args.cycles,
                "tmpfs": args.tmpfs,
                "postgres": subprocess.check_output(
                    ["initdb", "-V"], text=True
                ).strip(),
            }
        )
    )
    for i in range(args.rounds):
        for name in PROGRAMS if i % 2 == 0 else reversed(PROGRAMS):
            result = asyncio.run(measure(name, args.cycles, args.tmpfs))
            print(json.dumps(dict(round=i + 1, **result)), flush=True)


if __name__ == "__main__":
    main()
