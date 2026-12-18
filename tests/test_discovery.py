import unittest

from catalog_search.catalog import synthetic
from catalog_search.engine import Index, Product, Scan


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            Product("a", "Wireless speaker", "Audio", "Rechargeable."),
            Product("b", "Wireless headphones", "audio", "Compact."),
            Product("c", "Wireless charging pad", "Cables"),
            Product("d", "Outdoor lantern", "Lights"),
            Product("e", "Café travel mug", "Kitchen"),
        ]
        self.index = Index.build(self.rows)

    def test_category_partition_preserves_full_catalog_scores(self):
        full = self.index.search("wireless", 5)
        filtered = self.index.search("wireless", 5, category=" AUDIO ")
        self.assertEqual(
            filtered["hits"], [x for x in full["hits"] if x["category"].casefold() == "audio"]
        )
        self.assertEqual(filtered["postings_visited"], 2)
        self.assertEqual(filtered["candidates"], 2)
        self.assertEqual(self.index.category_counts["audio"], 2)

    def test_unknown_category_is_empty_not_unfiltered(self):
        self.assertEqual(self.index.search("wireless", category="none")["hits"], [])
        with self.assertRaises(ValueError):
            self.index.search("wireless", category="x" * 65)

    def test_suggestion_prefix_lookup_and_frequency(self):
        self.assertEqual(
            self.index.suggest("CA"),
            [{"term": "cables", "documents": 1}, {"term": "café", "documents": 1}],
        )
        self.assertEqual(self.index.suggest("wi"), [{"term": "wireless", "documents": 3}])
        self.assertEqual(self.index.suggest("wi", 1)[0]["term"], "wireless")

    def test_suggestions_have_bounded_inputs_and_no_wildcards(self):
        self.assertEqual(self.index.suggest("w"), [])
        self.assertEqual(self.index.suggest("wire drag"), [])
        self.assertEqual(self.index.suggest("zzzz"), [])
        with self.assertRaises(ValueError):
            self.index.suggest("wi", 21)

    def test_explanation_ties_out_to_score(self):
        result = self.index.search("wireless speaker missing", explain=True)
        top = result["hits"][0]
        self.assertEqual(top["id"], "a")
        details = {x["term"]: x for x in top["explanation"]}
        self.assertEqual(set(details), {"wireless", "speaker"})
        self.assertEqual(details["wireless"]["document_frequency"], 3)
        self.assertEqual(details["speaker"]["term_frequency"], 1)
        self.assertAlmostEqual(sum(r["contribution"] for r in details.values()), top["score"], places=8)
        self.assertNotIn("explanation", self.index.search("speaker")["hits"][0])

    def test_filters_match_full_scan_on_seeded_catalog(self):
        rows = list(synthetic(2000))
        index, linear = Index.build(rows), Scan(rows)
        for query in ("compact wireless", "cable", "lantern", "no-such-term"):
            for category in ("audio", "lights", "travel", "cables", "lighting"):
                actual = index.search(query, category=category)
                self.assertEqual(
                    [(x["id"], x["score"]) for x in actual["hits"]],
                    linear.search(query, category=category),
                )

    def test_saved_index_reconstructs_lookup_structures(self):
        saved = Index.from_wire(self.index.wire())
        self.assertEqual(saved.suggest("wi"), self.index.suggest("wi"))
        self.assertEqual(
            saved.search("wireless", category="cables", explain=True),
            self.index.search("wireless", category="cables", explain=True),
        )
