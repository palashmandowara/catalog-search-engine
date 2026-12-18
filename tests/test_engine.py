import math
import unittest

from catalog_search.catalog import synthetic
from catalog_search.engine import Index, Product, Scan


class SearchTests(unittest.TestCase):
    def test_hand_calculated_score(self):
        index = Index.build([Product("x", "lamp lamp", "a"), Product("y", "lamp", "b")])
        hits = index.search("lamp")["hits"]
        self.assertEqual([h["id"] for h in hits], ["x", "y"])
        expected = math.log1p(0.5 / 2.5) * 4.4 / (2 + 1.2 * (0.25 + 0.75 * 3 / 2.5))
        self.assertAlmostEqual(expected, hits[0]["score"], places=8)

    def test_unicode_casefold_and_repeated_query_term(self):
        index = Index.build([Product("01", "Straße CAFÉ", "audio")])
        self.assertEqual(
            index.search("STRASSE cafe\u0301")["hits"], index.search("strasse café CAFÉ")["hits"]
        )
        self.assertEqual(["01"], [x["id"] for x in index.search("strasse")["hits"]])

    def test_stable_ties_and_top_k(self):
        index = Index.build([Product(id_, "USB hub", "electronics") for id_ in ("c", "a", "b")])
        result = index.search("usb", 2)
        self.assertEqual([h["id"] for h in result["hits"]], ["a", "b"])
        self.assertEqual((result["candidates"], result["postings_visited"]), (3, 3))

    def test_empty_query_empty_catalog_and_no_matches(self):
        empty = Index.build([])
        self.assertEqual(empty.search("lamp")["hits"], [])
        index = Index.build(synthetic(20))
        self.assertEqual(index.search("! ?")["hits"], [])
        self.assertEqual(index.search("nosuchsku")["candidates"], 0)

    def test_term_and_limit_bounds(self):
        index = Index.build([])
        for q, k in [
            ("x" * 257, 1),
            ("x", 0),
            ("x", 51),
            ("x", True),
            (" ".join(map(str, range(17))), 1),
        ]:
            with self.subTest(q=q[:15], k=k), self.assertRaises(ValueError):
                index.search(q, k)

    def test_reject_invalid_products_and_duplicates(self):
        for row in [None, {"id": ".. /"}, {"id": "a", "title": 3}, {"title": "a"}, {"extra": "a"}]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                Product.from_row(row)
        p = Product("same", "Title", "Type")
        with self.assertRaises(ValueError):
            Index.build([p, p])

    def test_agrees_with_pretokenized_full_scan(self):
        rows = list(synthetic(2000))
        index, scan = Index.build(rows), Scan(rows)
        queries = [
            "wireless audio",
            "mk000300",
            "series023 lamp",
            "north",
            "missing",
            "compact travel",
            "",
        ]
        for q in queries:
            for k in (1, 5, 50):
                with self.subTest(q=q, k=k):
                    hits = index.search(q, k)["hits"]
                    self.assertEqual([(h["id"], h["score"]) for h in hits], scan.search(q, k))
