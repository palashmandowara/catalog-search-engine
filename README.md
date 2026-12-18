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

A separate 50,000-product Windows experiment used 64 seeded category/term cases repeated three times. **All 192 ranked results matched the pretokenized full scan.** The median number of postings visited fell from **18,716.5** unfiltered to **2,345.5** when scoped to a single category. Filtered index p95 was **2.31 ms** versus **13.42 ms** for the scan on that local run. Run python -m scripts.bench_category to reproduce. Raw results are in evidence/category-benchmark.json. No production latency or throughput is claimed.

## Prove the failure behavior

```text
python -m scripts.crash_demo
python -m unittest discover -s tests -v
python -m catalog_search.bench --out evidence/benchmark.json
```

The crash demo is disposable: a child process abruptly exits after the next pointer is flushed but before its rename. A fresh reader still gets the old result. The child then exits after publishing, and another fresh reader gets the new result. The regression suite also covers valid and invalid batches, deterministic ties, Unicode, concurrent reader/writer visibility, overlapping writers, checksum corruption, and an unusable store.

Optional browser checks: install Playwright in a virtual environment, run `python -m playwright install chromium`, and then `python -m scripts.browser_smoke`. Alternatively set `CHROMIUM` to an existing compatible executable.

## How it works

1. **Index:** Normalize Unicode and split title, category, and description into terms. Map each term to a list of product IDs and term frequencies. Record each document length.
2. **Query:** Use OR matching. Add BM25 scores from query-term postings; repeated query terms do not change the score. Select the best K with a heap, breaking equal scores by product ID. BM25 accounts for term rarity, frequency, and document length. For `P` visited postings, `M` matched documents, and `K` requested results, ranking costs approximately `O(P + M log K)` time and `O(M)` query memory. Common terms can still touch much of the catalog.
3. **Publish:** Hold one OS writer lock. Build and checksum an immutable snapshot, flush it, then replace the small `CURRENT` pointer atomically on the same filesystem. Sync the directory on POSIX. The pointer also retains the previous reference. In-flight readers pin one generation; they never read unfinished files. On an integrity failure the read path can recover the previous snapshot and marks this in the UI/API. Incremental edits refuse to apply from a recovered snapshot to avoid silently losing prior work.
4. **Trade-off:** For low-write demos, full snapshot rebuilds remove the complexity of in-place edits, segment merges, and compaction. Larger or more frequently updated catalogs would need immutable segments and compaction, tighter memory bounds, and explicit retention. Historical and incomplete snapshots are not auto-deleted; do not prune a store while readers or writers are active. No typo correction, semantic ranking, sharding, multi-machine consistency, or production concurrency target is claimed.

## Verification results

The original 20 tests passed on Linux. The upgraded 28-test suite passed on Windows, including category and generation checks. Playwright/Chromium passed the same visible search, update, and new-result flow at desktop (1365×860) and mobile (390×840) widths without restarting the server. See the evidence directory for test output, the crash rehearsal, and the benchmark report. The test browser is optional; Python alone runs the application.

## Measured evidence

`evidence/benchmark.json` records a Linux/Python 3.12 run at 1k, 10k, and 50k synthetic products. Across **810 query executions**, indexed top-10 IDs, order, and rounded scores matched a pretokenized full scan using the same ranking rule. At 50k:

| Query family | Index p95 | Full-scan p95 | Samples |
| --- | ---: | ---: | ---: |
| Exact model | 0.09 ms | 32.24 ms | 90 per method |
| Broad two-term | 47.33 ms | 105.10 ms | 90 per method |
| No match | 0.05 ms | 35.41 ms | 90 per method |

The 50k snapshot was about **21.3 MB**, took **1.49 s** to publish, and **0.92 s** to reopen. These are one local single-process experiment, not HTTP latencies, relevance judgments, RPS, or production claims. The benchmark alternates indexed/scan timing order after warmup and uses a full-scan baseline that does not redo tokenization per query. Exact model matches are deliberately selective; the broad queries are the more conservative comparison.

## What to explain

Start with one model query. Show the one posting visited and the full scan checking every product. Then show a broad query, where the difference shrinks. Use the crash demo to explain why the pointer rename is the commit point and why a checksum detects corruption but does not make publication atomic. Explain what you would change if writes became frequent. Discuss process-crash testing rather than claiming verification against a power outage. POSIX directory synchronization is implemented; Windows process-crash behavior was verified separately; power-loss durability was not tested on either platform. Keep the index on trusted local storage; don't expose this demo server publicly.

References: [Stanford IR book: BM25](https://nlp.stanford.edu/IR-book/html/htmledition/okapi-bm25-a-non-binary-model-1.html) and [Python os.replace](https://docs.python.org/3/library/os.html#os.replace).
