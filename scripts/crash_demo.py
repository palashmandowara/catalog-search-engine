"""Kill a child writer at synchronized barriers; query from fresh processes."""

import json
import subprocess
import sys
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Thread

from catalog_search.engine import Product
from catalog_search.storage import Store

BEFORE = [("keep", "Old travel bottle"), ("old", "Old travel lantern")]
AFTER = [("keep", "New travel bottle"), ("new", "New travel charger")]
STAGES = ("snapshot-partial", "pointer-staged", "published")
OPS = [
    {"op": "delete", "id": "old"},
    {"op": "upsert", "product": {"id": "new", "title": "New travel charger", "category": "travel"}},
    {"op": "upsert", "product": {"id": "keep", "title": "New travel bottle", "category": "travel"}},
]
WORKER = """
import json
import sys
from catalog_search.storage import Store

def barrier(stage):
    if stage == sys.argv[2]:
        print(stage, flush=True)
        sys.stdin.buffer.read(1)

Store(sys.argv[1]).apply(json.loads(sys.argv[3]), failpoint=barrier)
"""


def writer_kill(folder, stage):
    with subprocess.Popen(
        [sys.executable, "-c", WORKER, str(folder), stage, json.dumps(OPS)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as child:
        signs = Queue(maxsize=1)
        reader = Thread(target=lambda: signs.put(child.stdout.readline().strip()), daemon=True)
        reader.start()
        try:
            seen = signs.get(timeout=15)
            if seen != stage or child.poll() is not None:
                raise AssertionError(f"Writer did not block at {stage!r}: {seen!r}.")
            if stage in {"snapshot-partial", "pointer-staged"}:
                pending = list(Path(folder).glob(".stage-*"))
                if len(pending) != 1 or pending[0].stat().st_size == 0:
                    raise AssertionError(f"Expected one populated temporary file at {stage}.")
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)
            reader.join(timeout=3)
        return child.returncode


def fresh_query(folder):
    result = subprocess.run(
        [sys.executable, "-m", "catalog_search", "--dir", str(folder), "query", "travel", "-k", "10"],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    info = json.loads(result.stdout)
    return (
        info["generation"],
        sorted((hit["id"], hit["title"]) for hit in info["hits"]),
        info["recovered"],
    )


def exercise():
    evidence = []
    for stage in STAGES:
        with TemporaryDirectory() as folder:
            primary = Store(folder)
            old = primary.build(Product(id_, title, "travel") for id_, title in BEFORE)
            exit_code = writer_kill(folder, stage)
            assert exit_code != 0, (stage, exit_code)
            generation, hits, recovered = fresh_query(folder)
            committed = stage == "published"
            assert hits == (AFTER if committed else BEFORE), (stage, hits)
            assert (generation == old.ref["id"]) == (not committed), (stage, generation)
            assert not recovered, (stage, generation)
            # Verify that the OS released the lock and subsequent publication works.
            next_ = primary.apply(
                [
                    {
                        "op": "upsert",
                        "product": {
                            "id": "extra",
                            "title": "Another travel item",
                            "category": "travel",
                        },
                    }
                ]
            )
            last_generation, last_hits, _ = fresh_query(folder)
            assert last_generation == next_.ref["id"]
            assert last_hits == sorted(hits + [("extra", "Another travel item")]), (stage, last_hits)
            evidence.append(
                {
                    "barrier": stage,
                    "writer_exit_code": exit_code,
                    "visible": "new generation" if committed else "old generation",
                    "visible_ids": [item[0] for item in hits],
                    "next_update_succeeded": True,
                }
            )
    return evidence


def main():
    print(json.dumps({"status": "PASS", "process_kill_trials": exercise()}, indent=2))


if __name__ == "__main__":
    main()
