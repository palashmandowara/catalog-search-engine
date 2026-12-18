"""Cross-check the actual persistent engine against an independent raw-catalog oracle."""

import random
import unittest
from tempfile import TemporaryDirectory

from catalog_search.catalog import synthetic
from catalog_search.engine import Product
from catalog_search.reference import Scan
from catalog_search.storage import Store
from scripts.crash_demo import exercise


class IndependentProof(unittest.TestCase):
    def check_queries(self, index, rows, seed, generation):
        rng = random.Random(seed)
        vocab = [
            "wireless",
            "cable",
            "audio",
            "compact",
            "mk000019",
            "vault",
            "headphones",
            "travel",
            "lantern",
            "charger",
            "café",
            "strasse",
            "bottle",
            "gh-not-real",
        ]
        fixed = [
            "",
            " !!!",
            "nosuchtoken",
            "wireless wireless",
            "café",
            "STRASSE",
            "identical mug",
            "mk000019",
        ]
        cases = [
            (text, k, category) for text in fixed for k in (1, 3, 10, 50) for category in ("", "audio")
        ]
        cases += [
            (
                " ".join(rng.choices(vocab, k=rng.randint(1, 5))),
                rng.choice((1, 3, 10, 50)),
                rng.choice(("", "audio", "travel", "Kitchen", "nonexistent")),
            )
            for _ in range(120)
        ]
        oracle = Scan(rows)
        for text, k, category in cases:
            with self.subTest(seed=seed, generation=generation, q=text, k=k, category=category):
                expected = oracle.search(text, k, category=category)
                actual = [
                    (r["id"], r["score"]) for r in index.search(text, k, category=category)["hits"]
                ]
                self.assertEqual(actual, expected)

    def test_seeded_oracle_before_and_after_add_edit_delete(self):
        for seed in (13, 37, 71):
            with self.subTest(seed=seed), TemporaryDirectory() as path:
                duplicate_a = Product("tie-a", "Identical mug café Straße", "Kitchen")
                duplicate_b = Product("tie-b", "Identical mug café Straße", "Kitchen")
                rows = {p.id: p.row() for p in [*synthetic(600, seed), duplicate_a, duplicate_b]}
                store = Store(path)
                store.build(Product.from_row(r) for r in rows.values())
                original = store.open()
                self.check_queries(original.index, list(rows.values()), seed, "before")
                self.assertEqual(
                    [x["id"] for x in original.index.search("identical mug")["hits"][:2]],
                    ["tie-a", "tie-b"],
                )
                added = Product("after-z", "Unique new vault charger", "audio").row()
                edited = {**rows["sku-000019"], "title": "Travel replacement bottle"}
                store.apply(
                    [
                        {"op": "delete", "id": "tie-a"},
                        {"op": "upsert", "product": added},
                        {"op": "upsert", "product": edited},
                    ]
                )
                del rows["tie-a"]
                rows["after-z"] = added
                rows["sku-000019"] = edited
                current = Store(path).open()
                self.assertNotEqual(original.ref, current.ref)
                self.assertFalse(current.index.search("mk000019")["hits"])
                self.assertEqual(current.index.search("vault")["hits"][0]["id"], "after-z")
                self.assertEqual(
                    [h["id"] for h in current.index.search("identical mug")["hits"]], ["tie-b"]
                )
                self.check_queries(current.index, list(rows.values()), seed, "after")

    def test_real_parent_kill_exercises_all_barriers_and_releases_lock(self):
        results = exercise()
        self.assertEqual(
            [r["visible"] for r in results], ["old generation", "old generation", "new generation"]
        )
        self.assertTrue(all(r["next_update_succeeded"] for r in results))
