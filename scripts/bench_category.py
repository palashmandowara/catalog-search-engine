"""Measure scoped postings against a pretokenized full-catalog scan."""

import json
import platform
from statistics import median
from time import perf_counter_ns

from catalog_search.bench import stats
from catalog_search.catalog import CATEGORIES, FEATURES, synthetic
from catalog_search.engine import Index
from catalog_search.reference import Scan

SIZE = 50_000
rows = list(synthetic(SIZE))
index, scan = Index.build(rows), Scan(p.row() for p in rows)
cases = [(category, feature) for category in CATEGORIES for feature in FEATURES]
indexed, linear, all_visits, filtered_visits = [], [], [], []
comparisons = 0
for category, query in cases:
    index.search(query, category=category)
    scan.search(query, category=category)
for repeat in range(3):
    for i, (category, query) in enumerate(cases):
        if (repeat + i) % 2:
            t = perf_counter_ns()
            expected = scan.search(query, category=category)
            linear.append((perf_counter_ns() - t) / 1e6)
            t = perf_counter_ns()
            actual = index.search(query, category=category)
            indexed.append((perf_counter_ns() - t) / 1e6)
        else:
            t = perf_counter_ns()
            actual = index.search(query, category=category)
            indexed.append((perf_counter_ns() - t) / 1e6)
            t = perf_counter_ns()
            expected = scan.search(query, category=category)
            linear.append((perf_counter_ns() - t) / 1e6)
        assert [(row["id"], row["score"]) for row in actual["hits"]] == expected
        comparisons += 1
        all_visits.append(len(index.postings.get(query, ())))
        filtered_visits.append(actual["postings_visited"])
output = {
    "os": platform.system(),
    "python": platform.python_version(),
    "size": SIZE,
    "generator_seed": 37,
    "categories": len(CATEGORIES),
    "matched_ranked_results": comparisons,
    "same_query_unscoped_postings_p50": median(all_visits),
    "scoped_postings_p50": median(filtered_visits),
    "scoped_index": stats(indexed),
    "pretokenized_full_catalog_scan": stats(linear),
    "scope": "In-process timings; seeded synthetic products, 64 cases repeated three times, top 10.",
}
print(json.dumps(output, indent=2))
