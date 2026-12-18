# Catalog Search

A local product search engine built in Python: inverted index, BM25 ranking, deterministic top-k, and immutable on-disk snapshots. No managed search engine, account, API key, or runtime dependency.

## Try it

Open a terminal in this folder. Use Python 3.10 or later (`py` instead of `python` on Windows if needed).

```text
python -m catalog_search build --synthetic 10000
python -m catalog_search query "wireless headphones" -k 5
python -m catalog_search serve
```

Open **http://127.0.0.1:8026/**. The default catalog is synthetic; no external data is used. Try `mk000019` for a precise model lookup and `wireless headphones` for a broad query. The UI reports matched documents, postings visited, and the loaded generation. The server is read-only and binds only to loopback.

To check updates without restarting the server, use a separate index directory and two terminals:

```text
python -m catalog_search --dir .demo-catalog build --input examples/products.jsonl
python -m catalog_search --dir .demo-catalog serve --port 8027
```

Open port 8027 and search `lantern`: it matches **Trail Lantern**. In the second terminal run:

```text
python -m catalog_search --dir .demo-catalog apply examples/update.jsonl
```

Click Search again. **Amber Travel Lantern** replaces the old product and the generation changes. The API is `GET /api/search?q=lantern&k=5`; `GET /healthz` reports the loaded generation, number of documents, and whether a fallback was used.

## Filters, suggestions, and score explanations

- Choose a category to scan only its posting lists. Scores keep the same catalog-wide BM25 statistics, so a filter changes eligible products without changing the score for any surviving result.
- Type a prefix of at least two characters for lexical suggestions. A binary search locates the first dictionary term and then reads at most K completions. The dictionary comes from the validated snapshot.
- Expand **Why this matched** to see the query terms, their counts in this product and across the catalog, and their contribution to the result score.

Use the query command with --category audio and --explain, or the suggest command with a prefix like headp. The read-only HTTP endpoints are /api/categories, /api/suggest?q=headp, and /api/search?q=wireless&category=audio&explain=1.

The category lookup costs extra memory and rebuild time because it holds a second set of references to postings. It does not change the on-disk format. Queries still read a single immutable generation.

A separate 50,000-product Windows experiment used 64 seeded category/term cases repeated three times. **All 192 ranked results matched the pretokenized full scan.** The median number of postings visited fell from **18,716.5** unfiltered to **2,345.5** when scoped to a single category. Filtered index p95 was **2.56 ms** versus **14.10 ms** for the scan on that local run. Run python -m scripts.bench_category to reproduce. Raw results are in evidence/category-benchmark.json. No production latency or throughput is claimed.

## Prove the failure behavior

```text
python -m scripts.crash_demo
python -m unittest discover -s tests -v
python -m catalog_search.bench --out evidence/benchmark.json
```

The crash demo uses a disposable index. A writer child announces a barrier over stdout, then blocks on a pipe. The parent forcibly terminates it at (1) a half-written snapshot, (2) a fully written replacement pointer staged before its atomic rename, and (3) after publication. Separate CLI subprocesses reopen the index from disk. The first two see the complete old generation; the third sees the complete new one. Each trial verifies a subsequent update, including lock release. This tests process loss, not unplugging a disk or losing power.

An independently implemented full-scan oracle tokenizes raw product fields and computes BM25 without importing the index or its ranking functions. Ordered IDs and scores are compared on 1,104 seeded cases across catalogs before and after inserts, edits, and deletions. Tests cover ties, repeated terms, empty and unknown queries, multiple K values and case-insensitive category filters; failing cases identify the seed, generation and query.

Optional browser checks: install Playwright in a virtual environment, run `python -m playwright install chromium`, and then `python -m scripts.browser_smoke`. Alternatively set `CHROMIUM` to an existing compatible executable.

## How it works

1. **Index:** Normalize Unicode and split title, category, and description into terms. Map each term to a list of product IDs and term frequencies. Record each document length.
2. **Query:** Use OR matching. Add BM25 scores from query-term postings; repeated query terms do not change the score. Select the best K with a heap, breaking equal scores by product ID. BM25 accounts for term rarity, frequency, and document length. For `P` visited postings, `M` matched documents, and `K` requested results, ranking costs approximately `O(P + M log K)` time and `O(M)` query memory. Common terms can still touch much of the catalog.
3. **Publish:** Hold one OS writer lock. Build and checksum an immutable snapshot, flush it, then replace the small `CURRENT` pointer atomically on the same filesystem. Sync the directory on POSIX. The pointer also retains the previous reference. In-flight readers pin one generation; they never read unfinished files. On an integrity failure the read path can recover the previous snapshot and marks this in the UI/API. Incremental edits refuse to apply from a recovered snapshot to avoid silently losing prior work.
4. **Trade-off:** For low-write demos, full snapshot rebuilds remove the complexity of in-place edits, segment merges, and compaction. Larger or more frequently updated catalogs would need immutable segments and compaction, tighter memory bounds, and explicit retention. Historical and incomplete snapshots are not auto-deleted; do not prune a store while readers or writers are active. No typo correction, semantic ranking, sharding, multi-machine consistency, or production concurrency target is claimed.

## Verification results

The 30-test suite includes persistent index and raw-catalog comparisons, ranked search, HTTP, checksum fallback, concurrent readers and a competing writer, and the real parent-kill experiment. Chrome acceptance covered category filtering, autocomplete and explanations at desktop and mobile widths. See the evidence directory and GitHub Actions for the verification scope.

## Measured evidence

**Windows / Python 3.14.7**, 1k, 10k and 50k synthetic products (seed 37). There were 90 query cases per size, repeated three times, with top K=10. All 810 ranked comparisons matched the independent scan. At 50k:

| Query family | Index median / p95 | Scan median / p95 | Samples per method |
| --- | ---: | ---: | ---: |
| Exact model | 0.034 / 0.041 ms | 13.21 / 15.46 ms | 90 |
| Broad two-term | 11.20 / 14.27 ms | 25.07 / 28.18 ms | 90 |
| No match | 0.025 / 0.035 ms | 12.95 / 16.26 ms | 90 |

The 50k snapshot was **21,302,472 bytes**, published in **1.05 s**, and reopened in **0.62 s**. The full scan won one of the 90 broad-query trials at 1k; per-family win counts are in evidence/benchmark.json. Timing follows an untimed warmup, alternates execution order, uses perf_counter_ns and reports nearest-rank p95. The baseline pretokenizes once; neither query timing includes disk I/O or HTTP. These are synthetic, single-process measurements, not production throughput or relevance claims.

## What to explain

Start with one model query. Show the one posting visited and the full scan checking every product. Then show a broad query, where the difference shrinks. Use the crash demo to explain why the pointer rename is the commit point and why a checksum detects corruption but does not make publication atomic. Explain what you would change if writes became frequent. Discuss process-crash testing rather than claiming verification against a power outage. POSIX directory synchronization is implemented; Windows process-crash behavior was verified separately; power-loss durability was not tested on either platform. Keep the index on trusted local storage; don't expose this demo server publicly.

References: [Stanford IR book: BM25](https://nlp.stanford.edu/IR-book/html/htmledition/okapi-bm25-a-non-binary-model-1.html) and [Python os.replace](https://docs.python.org/3/library/os.html#os.replace).
