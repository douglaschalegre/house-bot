"""Read benchmark JSONL and report medians across complete Python/Rust pairs."""

import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median


def metrics(record):
    yield "RSS before (MiB)", record["before"]["rss"]
    yield "RSS after (MiB)", record["after"]["rss"]
    if record["peak_rss"] is not None:
        yield "Peak RSS (MiB)", record["peak_rss"]
        yield "PSS after (MiB)", record["after"]["pss"]
        yield "Swap after (MiB)", record["after"]["swap"]
    for name in ("cpu_ms", "total_ms", "p50_ms", "p95_ms"):
        yield name, record[name]
    yield from record["by_event_ms"].items()


def summarize(path):
    metadata, *runs = map(json.loads, path.read_text().splitlines())
    rounds = len(runs) // 2
    expected = {(i + 1, lang) for i in range(rounds) for lang in ("python", "rust")}
    actual = {(r["round"], r["program"]) for r in runs}
    if not rounds or actual != expected or len(runs) != len(expected):
        raise ValueError(f"Incomplete or duplicate rounds in {path}")
    if len({r["events"] for r in runs}) != 1:
        raise ValueError("Event counts differ")
    values = defaultdict(lambda: {"python": [], "rust": []})
    for run in runs:
        for key, value in metrics(run):
            values[key][run["program"]].append(value)
    print(
        f"\n{path} · {rounds} pairs · {runs[0]['events']} events per run · tmpfs={metadata['tmpfs']}"
    )
    print(f"{'Metric':<20} {'Python':>10} {'Rust':>10} {'Change':>10}")
    for key, samples in values.items():
        py, rs = median(samples["python"]), median(samples["rust"])
        delta = f"{100 * (rs / py - 1):+.1f}%" if py else "—"
        print(f"{key:<20} {py:10.3f} {rs:10.3f} {delta:>10}")


if __name__ == "__main__":
    if not sys.argv[1:]:
        raise SystemExit("Usage: python summary.py RESULTS.jsonl [...]")
    for file in sys.argv[1:]:
        summarize(Path(file))
