import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from catalog_search.engine import Product
from catalog_search.server import Reader
from catalog_search.storage import Store, StoreError

OLD = Product("a", "Old lantern", "garden")
NEW = Product("a", "New charger", "electronics")


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name))
        self.first = self.store.build([OLD])
        self.op = {"op": "upsert", "product": NEW.row()}

    def test_restart_loads_persisted_index_without_reindexing(self):
        reopened = Store(self.tmp.name).open()
        self.assertEqual(reopened.ref, self.first.ref)
        self.assertEqual(reopened.index.search("lantern")["hits"][0]["id"], "a")

    def test_updates_and_deletes_publish_once(self):
        second = self.store.apply(
            [
                {"op": "delete", "id": "a"},
                {"op": "upsert", "product": Product("b", "Amber charger", "electronics").row()},
            ]
        )
        reopened = self.store.open()
        self.assertNotEqual(second.ref, self.first.ref)
        self.assertEqual(second.ref, reopened.ref)
        self.assertEqual(list(reopened.index.docs), ["b"])

    def test_invalid_patch_does_not_change_pointer(self):
        with self.assertRaises(ValueError):
            self.store.apply([self.op, {"op": "delete", "id": "missing"}])
        self.assertEqual(self.store.open().ref, self.first.ref)
        with self.assertRaises(ValueError):
            self.store.apply([self.op] * 2)
        self.assertEqual(self.store.open().ref, self.first.ref)

    def test_invalid_rebuild_does_not_change_pointer(self):
        with self.assertRaises(ValueError):
            self.store.build([OLD, OLD])
        self.assertEqual(self.store.open().ref, self.first.ref)

    def test_checksum_fallback_is_visible_and_prevents_updates(self):
        second = self.store.apply([self.op])
        file = Path(self.tmp.name) / f"index-{second.ref['id']}.json"
        data = bytearray(file.read_bytes())
        data[-2] ^= 1
        file.write_bytes(data)
        reopened = self.store.open()
        self.assertTrue(reopened.recovered)
        self.assertEqual(reopened.ref, self.first.ref)
        with self.assertRaises(StoreError):
            self.store.apply([self.op])
        fixed = self.store.build([NEW])
        self.assertFalse(self.store.open().recovered)
        self.assertEqual(fixed.ref, self.store.open().ref)

    def test_both_snapshots_invalid_fails_closed(self):
        second = self.store.apply([self.op])
        for ref in (self.first.ref, second.ref):
            (Path(self.tmp.name) / f"index-{ref['id']}.json").write_bytes(b"invalid")
        with self.assertRaises(StoreError):
            self.store.open()

    def test_malformed_pointer_fails_closed(self):
        self.store.pointer.write_bytes(b'{"active":')
        with self.assertRaises(StoreError):
            self.store.open()

    def _crash(self, stage):
        code = """
import json, os, sys
from catalog_search.storage import Store
op=json.loads(sys.argv[2])
def crash(step):
    if step == sys.argv[3]:
        os._exit(83)
Store(sys.argv[1]).apply([op], failpoint=crash)
"""
        return subprocess.run(
            [sys.executable, "-c", code, self.tmp.name, json.dumps(self.op), stage],
            capture_output=True,
            check=False,
            timeout=8,
        )

    def test_abrupt_process_exit_before_atomic_pointer_rename(self):
        for stage in ("snapshot-durable", "pointer-staged"):
            completed = self._crash(stage)
            self.assertEqual(completed.returncode, 83, completed.stderr)
            snapshot = Store(self.tmp.name).open()
            self.assertEqual(snapshot.ref, self.first.ref)
            self.assertEqual(len(snapshot.index.search("lantern")["hits"]), 1)
            self.assertEqual(snapshot.index.search("charger")["hits"], [])
        # A subsequent writer can proceed without removing a stale lock.
        self.assertNotEqual(self.store.apply([self.op]).ref, self.first.ref)

    def test_abrupt_process_exit_after_commit_keeps_new_snapshot(self):
        completed = self._crash("published")
        self.assertEqual(completed.returncode, 83, completed.stderr)
        snapshot = Store(self.tmp.name).open()
        self.assertNotEqual(snapshot.ref, self.first.ref)
        self.assertEqual(snapshot.index.search("charger")["hits"][0]["id"], "a")

    def test_reader_sees_old_during_staging_then_new_after_commit(self):
        staged, release = Event(), Event()
        errors = []
        reader = Reader(self.store)

        def hold(stage):
            if stage == "pointer-staged":
                staged.set()
                if not release.wait(5):
                    raise RuntimeError("Test timed out.")

        def write():
            try:
                self.store.apply([self.op], failpoint=hold)
            except Exception as exc:
                errors.append(exc)

        t = Thread(target=write)
        t.start()
        try:
            self.assertTrue(staged.wait(5))
            self.assertEqual(reader.snapshot().ref, self.first.ref)
            with self.assertRaisesRegex(StoreError, "Another writer"):
                self.store.apply([self.op])
        finally:
            release.set()
            t.join(6)
        self.assertFalse(t.is_alive())
        self.assertFalse(errors)
        self.assertEqual(reader.snapshot().index.search("lantern")["hits"], [])
        self.assertEqual(reader.snapshot().index.search("charger")["hits"][0]["id"], "a")
