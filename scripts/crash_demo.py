"""Show the publication boundary by abruptly exiting disposable worker processes."""

import subprocess
import sys
from tempfile import TemporaryDirectory

from catalog_search.engine import Product
from catalog_search.storage import Store

WRITER = """
import os, sys
from catalog_search.storage import Store
def fail(step):
    if step == sys.argv[2]:
        os._exit(83)
Store(sys.argv[1]).apply([{"op":"upsert","product":{"id":"one","title":"New charger","category":"travel"}}], failpoint=fail)
"""


def main():
    with TemporaryDirectory() as folder:
        store = Store(folder)
        original = store.build([Product("one", "Old lantern", "travel")])
        print(f"Initial snapshot {original.ref['id'][:8]}: Old lantern")
        for stage in ("pointer-staged", "published"):
            run = subprocess.run([sys.executable, "-c", WRITER, folder, stage], timeout=15, check=False)
            assert run.returncode == 83
            fresh = Store(folder).open()  # New reader: disk state, not the old in-memory index.
            before = stage == "pointer-staged"
            assert (fresh.ref == original.ref) == before
            assert bool(fresh.index.search("lantern")["hits"]) == before
            assert bool(fresh.index.search("charger")["hits"]) != before
            title = fresh.index.docs["one"].title
            print(f"Writer exited at {stage}: reopened {fresh.ref['id'][:8]} -> {title}")
        print("PASS: no partially published update survived; committed update did.")


if __name__ == "__main__":
    main()
