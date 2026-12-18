"""Benchmark equivalent BM25 ranking, not disk reads or HTTP. Seeded synthetic data."""

import json
import math
import platform
from argparse import ArgumentParser
from collections import defaultdict
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .catalog import CATEGORIES, FEATURES, synthetic
from .reference import Scan
from .storage import Store


def milliseconds(start):
    return (perf_counter_ns() - start) / 1_000_000


def p95(values):
    return sorted(values)[math.ceil(len(values) * 0.95) - 1]


def stats(values):
    return {"n": len(values), "p50_ms": round(median(values), 5), "p95_ms": round(p95(values), 5)}


def workload(size):
    ids = [(i * 7927 + 19) % size for i in range(30)]
    kinds = [word for words in CATEGORIES.values() for word in words]
    return (
        [("exact_model", f"mk{i:06d}") for i in ids]
        + [
            ("broad_category", f"{FEATURES[i % len(FEATURES)]} {kinds[i % len(kinds)]}")
            for i in range(30)
        ]
        + [("miss", f"nosuchmodel{i:05d}") for i in range(30)]
    )


def run(size, repeats):
    rows = list(synthetic(size))
    scan = Scan(p.row() for p in rows)
    with TemporaryDirectory() as d:
        store = Store(d)
        start = perf_counter_ns()
        store.build(rows)
        publish = milliseconds(start)
        start = perf_counter_ns()
        snap = store.open()
        reopen = milliseconds(start)
        index = snap.index
        indexed, baseline, examined = (defaultdict(list) for _ in range(3))
        tasks = workload(size)
        for family, query in tasks:
            index.search(query)
            scan.search(query)
        matches = 0
        scan_faster = defaultdict(int)
        for rep in range(repeats):
            # Alternate order to reduce systematic first/second-run effects.
            for i, (family, query) in enumerate(tasks):
                if (i + rep) % 2:
                    start = perf_counter_ns()
                    full = scan.search(query)
                    t_full = milliseconds(start)
                    start = perf_counter_ns()
                    result = index.search(query)
                    t_index = milliseconds(start)
                else:
                    start = perf_counter_ns()
                    result = index.search(query)
                    t_index = milliseconds(start)
                    start = perf_counter_ns()
                    full = scan.search(query)
                    t_full = milliseconds(start)
                assert [(r["id"], r["score"]) for r in result["hits"]] == full, query
                matches += 1
                scan_faster[family] += int(t_full < t_index)
                indexed[family].append(t_index)
                baseline[family].append(t_full)
                examined[family].append(result["postings_visited"])
        return {
            "documents": size,
            "identical_top10_results": matches,
            "distinct_query_cases": len(set(tasks)),
            "warmup_cases_per_method": len(tasks),
            "snapshot_bytes": snap.ref["bytes"],
            "publish_ms": round(publish, 3),
            "reopen_ms": round(reopen, 3),
            "queries": {
                f: {
                    "index": stats(indexed[f]),
                    "scan_faster_trials": scan_faster[f],
                    "scan": stats(baseline[f]),
                    "scan_documents_per_query": size,
                    "index_postings_p50": median(examined[f]),
                    "index_postings_max": max(examined[f]),
                }
                for f in indexed
            },
        }


def main():
    ap = ArgumentParser()
    ap.add_argument("--sizes", type=int, nargs="+", default=[1000, 10000, 50000])
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    if not 1 <= args.repeats <= 20:
        ap.error("repeats must be between 1 and 20")
    cpu = platform.processor()
    if platform.system() == "Linux":
        cpu = next(
            (
                line.split(":", 1)[1].strip()
                for line in Path("/proc/cpuinfo").read_text().splitlines()
                if line.startswith("model name")
            ),
            cpu,
        )
    result = {
        "environment": {
            "python": platform.python_version(),
            "os": platform.system(),
            "arch": platform.machine(),
            "cpu": cpu,
        },
        "experiment": "In-memory BM25 with pretokenized, full-document scan versus inverted postings; top K=10",
        "synthetic_seed": 37,
        "repeats": args.repeats,
        "k": 10,
        "timing": "perf_counter_ns; warmup both methods, alternate execution order; p95 nearest-rank; no HTTP or disk in query timings",
        "runs": [run(size, args.repeats) for size in args.sizes],
    }
    text = json.dumps(result, indent=2) + "\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8", newline=chr(10))
    print(text, end="")


if __name__ == "__main__":
    main()
