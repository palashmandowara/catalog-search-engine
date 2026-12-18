"""Atomic generation publication with a checked fallback and OS writer lock."""

import hmac
import json
import os
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from .engine import Index, Product

MAX_BYTES = 192 * 1024 * 1024
GEN = re.compile(r"[0-9a-f]{32}\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")


class StoreError(RuntimeError):
    pass


def json_bytes(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def fsync_directory(path):
    # POSIX requires the directory sync to make a rename durable. Windows has
    # no portable equivalent through os.open; see the documented guarantee.
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def atomic_file(path, data, before_replace=lambda: None, after_partial=None):
    tmp = path.parent / (".stage-" + uuid.uuid4().hex)
    try:
        with tmp.open("xb") as f:
            if after_partial is None:
                f.write(data)
            else:
                split = len(data) // 2
                f.write(memoryview(data)[:split])
                f.flush()
                after_partial()
                f.write(memoryview(data)[split:])
            f.flush()
            os.fsync(f.fileno())
        before_replace()
        os.replace(tmp, path)
        fsync_directory(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def writer_guard(root):
    """Exclusive, non-blocking lock released by the OS even on process death."""
    with (root / ".writer.lock").open("a+b") as f:
        if os.name == "nt":
            import msvcrt

            if f.seek(0, 2) == 0:
                f.write(b"\0")
                f.flush()
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise StoreError("Another writer is active; retry after it finishes.") from exc
        else:
            import fcntl

            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise StoreError("Another writer is active; retry after it finishes.") from exc
        yield


@dataclass(frozen=True, slots=True)
class Loaded:
    ref: dict
    index: Index
    recovered: bool


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.pointer = self.root / "CURRENT"

    def manifest(self):
        try:
            with self.pointer.open("rb") as f:
                data = f.read(4097)
            if len(data) > 4096:
                raise ValueError
            result = json.loads(data)
            if not isinstance(result, dict) or result["schema"] != 1:
                raise ValueError
            return result
        except FileNotFoundError:
            raise
        except (ValueError, KeyError, TypeError, UnicodeError) as exc:
            raise StoreError("CURRENT is unreadable; restore from a known-good backup.") from exc

    def load_ref(self, record):
        if not isinstance(record, dict) or set(record) != {"id", "sha256", "bytes"}:
            raise ValueError("Malformed snapshot reference.")
        id_, digest, length = record["id"], record["sha256"], record["bytes"]
        if (
            not isinstance(id_, str)
            or not GEN.fullmatch(id_)
            or not isinstance(digest, str)
            or not HEX.fullmatch(digest)
        ):
            raise ValueError("Invalid snapshot identifier.")
        if type(length) is not int or not 1 <= length <= MAX_BYTES:
            raise ValueError("Invalid snapshot length.")
        with (self.root / f"index-{id_}.json").open("rb") as f:
            raw = f.read(length + 1)
        if len(raw) != length or not hmac.compare_digest(sha256(raw).hexdigest(), digest):
            raise ValueError("Snapshot integrity check failed.")
        return Index.from_wire(json.loads(raw))

    def open(self, manifest=None):
        manifest = self.manifest() if manifest is None else manifest
        for index, key in enumerate(("active", "previous")):
            ref = manifest.get(key)
            if ref is None:
                continue
            try:
                return Loaded(ref, self.load_ref(ref), recovered=bool(index))
            except (ValueError, KeyError, TypeError, AttributeError, OSError):
                continue
        raise StoreError("No intact published snapshot exists.")

    def transact(self, mutate, *, create=False, allow_rebuild=False, failpoint=None):
        self.root.mkdir(parents=True, exist_ok=True)
        with writer_guard(self.root):
            try:
                previous = self.open()
            except FileNotFoundError:
                if not create:
                    raise StoreError("No index yet; run build first.") from None
                previous = None
            if previous and previous.recovered and not allow_rebuild:
                raise StoreError(
                    "Recovered a previous snapshot; rebuild from authoritative input before applying changes."
                )
            next_index = mutate(previous.index if previous else None)
            data = json_bytes(next_index.wire())
            if len(data) > MAX_BYTES:
                raise StoreError("Snapshot is above the storage limit.")
            ident = uuid.uuid4().hex
            ref = {"id": ident, "sha256": sha256(data).hexdigest(), "bytes": len(data)}
            atomic_file(
                self.root / f"index-{ident}.json",
                data,
                after_partial=(lambda: failpoint("snapshot-partial")) if failpoint else None,
            )
            if failpoint:
                failpoint("snapshot-durable")
            # This rename is the commit point. Readers see old CURRENT or new CURRENT, never a partial body.
            pointer = {"schema": 1, "active": ref, "previous": previous.ref if previous else None}
            atomic_file(
                self.pointer,
                json_bytes(pointer),
                lambda: failpoint("pointer-staged") if failpoint else None,
            )
            if failpoint:
                failpoint("published")
            return Loaded(ref, next_index, False)

    def build(self, products, **kwargs):
        return self.transact(lambda _: Index.build(products), create=True, allow_rebuild=True, **kwargs)

    def apply(self, operations, **kwargs):
        ops = list(operations)
        if not ops:
            raise ValueError("An update batch cannot be empty.")

        def mutate(index):
            docs = dict(index.docs)
            seen = set()
            for row in ops:
                if not isinstance(row, dict):
                    raise ValueError("Each operation must be a JSON object.")
                op = row.get("op")
                if op == "upsert" and set(row) == {"op", "product"}:
                    product = Product.from_row(row["product"])
                    id_ = product.id
                    docs[id_] = product
                elif op == "delete" and set(row) == {"op", "id"} and isinstance(row["id"], str):
                    id_ = row["id"]
                    if id_ not in docs:
                        raise ValueError(f"Cannot delete unknown ID: {id_}.")
                    del docs[id_]
                else:
                    raise ValueError("Use an upsert with product or a delete with id.")
                if id_ in seen:
                    raise ValueError(f"Duplicate update operation for {id_}.")
                seen.add(id_)
            return Index.build(docs.values())

        return self.transact(mutate, **kwargs)
