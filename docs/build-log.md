# Build log

A running record of how the query-population dataset was built. Source material for a later
technical article. Every number here comes from a script in `scripts/`; generated tables live in
`docs/population-stats.md` and `docs/qac-anomalies.md`.

Decisions so far: MIT license, Python, DuckDB as the only data dependency.

---

## 2026-12-04 · 1. Goal

Build a frequency-enriched query population: real query text + real query frequency (from
AmazonQAC), joined to human relevance judgments (Amazon ESCI, US locale). First question is not
"how to sample" but "what is in the data, how big, how clean".

## 2026-12-04 · 2. Sizing the sources before downloading

- **AmazonQAC** (HF `amazon/AmazonQAC`, CDLA-Permissive-2.0): 20 train parquet files × ~2.96 GB
  = **~59 GB**, plus a 7 MB test file. 395M rows, one row per search event: `query_id`,
  `session_id`, `prefixes[]`, `first_prefix_typed_time`, `final_search_term`, `search_time`,
  `popularity`.
- **Amazon ESCI** (GitHub `amazon-science/esci-data`, Apache-2.0).

Reading only the parquet footers (`parquet_metadata()` over HTTP) showed where the bytes are, per
file: `prefixes` 1.19 GB, `session_id` 0.91 GB, `final_search_term` 0.33 GB, `popularity` 0.03 GB.
**Projecting just `final_search_term` + `popularity` cuts the transfer from 59 GB to ~7 GB.**
Parquet's columnar layout + HTTP range requests did the work; no full download needed.

## 2026-12-04 · 3. Gotcha: ESCI parquet files are Git LFS pointers

The GitHub "raw" URLs return 133-byte LFS pointer files, not parquet. Fetch from
`media.githubusercontent.com/media/...` and check for the `PAR1` magic bytes.
→ `scripts/fetch_esci.py`

ESCI US locale: **97,345 unique queries, 1.82M judgments** (74,887 train / 22,458 test queries).
Some ESCI queries carry stray whitespace (e.g. `" revent 80 cfm"`), so a normalized join key is
needed.

## 2026-12-04 · 4. Pilot on one QAC file before the full run

One file (19.8M rows, 8.1M unique terms), aggregated remotely in ~11 s:
- `popularity` is **constant per term** (0 inconsistent of 8.1M), so it is a per-term attribute.
  Never sum it across rows.
- Terms are already lowercased and trimmed upstream.
- Event count per term correlates with popularity only moderately (Pearson on logs: 0.74).

## 2026-12-04 · 5. Full population build

`scripts/build_qac_population.py`: per file, DuckDB reads the two columns over HTTP and writes a
small aggregate `(term, n_rows, min_pop, max_pop)` to `data/qac/parts/`. The script is resumable
(a part counts only once fully written), then merges into `data/qac/population.parquet`. About 5
minutes for all 20 files.

Reconciles with the dataset card: **395,550,004 events, 39,588,974 unique terms** (card: 395M,
40M). 0 terms with inconsistent popularity.

Gotcha: DuckDB 2.0 removed `fetchone()` on relations (the final summary line crashed after the
data was written). Fixed to `fetchall()[0]`.

## 2026-12-04 · 6. Population shape and ESCI overlap

`scripts/report_population.py` → `docs/population-stats.md`, `data/joined/qac_esci.parquet`.

Population:
- Heavy head: **1.4% of unique terms carry 50% of traffic**. The top 1% of terms carry 47%, the
  top 10% carry 68%.
- Median popularity is 3. **24.5M of 39.6M terms (62%) have popularity < 4**, which contradicts
  the card's "search terms that appeared at least 4 times in 4 sessions". The meaning of
  `popularity` needs care (see step 7).
- Query length: 3 words is the mode (31% of terms). By traffic, 2–3 word queries carry 54%.

Join (normalized key = lowercase, trim, collapse whitespace):
- **48,066 of 97,345 ESCI US queries (49.4%) are found in AmazonQAC**, about the same in the
  train (49.8%) and test (47.9%) splits. Normalization adds just 1 match over exact matching.
  QAC terms are already clean, and there are 0 key collisions.
- These 48k queries are only 0.12% of QAC unique terms but **11.8% of QAC traffic**, carrying
  908k judgments.
- Matched queries are strongly head-skewed. ESCI contains **69% of QAC terms with popularity
  ≥ 10k** and 25% of those at 1k–10k, but only 0.03% of popularity-1 terms. Median popularity
  of matched queries is 34, against 3 for the population. Still, matches exist in every band:
  2,743 matched queries have popularity 1. The join is a head/torso-heavy benchmark with a thin
  but non-empty tail.
- Judgments per matched query: median 16. Labels: E 74%, S 17%, C 2%, I 6%.

## 2026-12-04 · 6b. Reproducibility fix: ties make reports non-deterministic

Re-running the report changed numbers. `ntile()` over popularity with massive ties (median = 3,
25M terms have popularity ≤ 3) assigned boundary terms arbitrarily, and `ORDER BY … LIMIT`
lists and `any_value()` did the same. Fixes: explicit tie-breakers on every window and ordered
limit, `min()` instead of `any_value()`. Deciles were replaced by fixed popularity bands (1, 2–3,
4–9, 10–99, …), because deciles of a variable that is mostly ties mean nothing. Verified: two
consecutive runs produce byte-identical reports.

Lesson for the sampler: **any rank- or quantile-based stratum (head/torso/tail by percentile)
on this data must define tie handling explicitly**, or the strata are not reproducible.

## 2026-12-04 · 7. Anomalies found, investigation in progress

1. **Doubled events.** Among head terms (popularity ≥ 1000), 18,230 have events ≈ popularity,
   but **5,799 have exactly 2× events** (e.g. `laptop` 147,272 events / popularity 73,980).
   These 5,799 terms hold 36.9M events. A first check on one file found no duplicate
   `query_id`s, and only ~3% of rows repeat (session, time, prefixes) within the file.
   Hypothesis: the copies sit in *other* files.
2. **Missing head queries.** Some of the most-judged ESCI queries are absent from QAC train
   altogether: `iphone charger`, `nintendo switch`, `sunglasses`, `dresser`, `iphone xr`, while
   variants (`iphone chargers`, `nintendo switch lite`) are present. Quick check: they *do* appear
   in the 20k-row QAC test split. So they were filtered out of train, not rare.

Gotcha: remote range reads hit Hugging Face's anonymous rate limit (HTTP 429, 3000 resolver
requests / 5 min) on the second heavy remote query. For full-column checks, download whole files
once (`scripts/fetch_qac_files.py`, one request per file). A clean re-run of
`build_qac_population.py` may also hit the limit; it is resumable, so just re-run it.

→ `scripts/check_qac_anomalies.py` → `docs/qac-anomalies.md`

## 2026-12-04 · 8. Anomalies explained

First run on 2 of the 20 full train files, then confirmed on 3. All train files cover
2023-09-01 … 2023-09-30.

**Doubled events: every event of ~22% of terms was written twice.** Treat an event as
(term, session_id, search_time, prefixes). Rows of "doubled" head terms have a twin in the same
file 5.03% of the time and in the other downloaded file 4.99% of the time. Normal terms show
0.001% for both. If every event of a doubled term has exactly one copy, with a fresh
`query_id`, placed in a random one of 20 files, both numbers should be 1/20 = 5%. That is what
we see. Over the whole population, 8.55M terms (141M rows) sit at ratio ≈ 2. Total popularity
(324.7M) is about what remains of the 395.6M rows once the copies are removed.

Consequences:
- **`popularity` is the reliable frequency.** It behaves like a de-duplicated event count. The
  raw row count (`n_rows`) over-counts a fifth of the vocabulary by 2×. Use `popularity` as the
  traffic weight.
- The card says popularity counts occurrences before filtering. That fits the 3.95M terms where
  rows < popularity (events dropped after counting). It does not fit the "≥ 4 times in 4
  sessions" rule, since 62% of terms have popularity < 4. Unresolved; documented as is.

**Confirmed with a third file** (`fetch_qac_files.py 0 1 2 --test`). The prediction was 5%
same-file and 10% in the other two files. Measured: **5.02% and 10.02%**. Normal terms: 0.001%
and 0.002%. The duplication model holds.

**Missing head queries: ~25% of terms are held out of train, regardless of frequency.** Group
the QAC test split's terms by how often they occur in that 20k-search sample. The share absent
from train is flat: 26% (1 test event), 25% (2), 26% (3–4). A term seen twice in a random 20k
sample is a head term, yet it is still missing a quarter of the time. This matches the card's
"train/test overlap of unique search terms: 74%". It looks like a deliberate term-level holdout,
not filtering by rarity. (5+ test events: 2 of 28 missing, too few to read.)

Consequences:
- The train population is **not** the full September 2023 vocabulary. About a quarter of terms,
  head included, are missing at random. This partly explains why only 49% of ESCI US queries
  match. The rest is ESCI's bias towards hard, long-tail queries.
- Shape statistics (concentration, length mix) should survive a random term-level holdout.
  Absolute traffic totals and the presence of any particular query should not be trusted.
- Adult terms (`dildo`, `vibrator`) are also absent from test, which is consistent with content
  filtering. That's a separate mechanism.

## Open after this step

- Decide head/torso/tail definitions on `popularity`, with explicit tie handling.
- First sampler on `data/qac/population.parquet` and the 48k-query judged subset
  `data/joined/qac_esci.parquet`.
