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

## 2026-12-04 · 9. Head / torso / tail and first case candidates

`scripts/build_strata_candidates.py` → `docs/strata.md`, `cases/candidates-seed42.csv`.

**Eligibility first.** Before stratifying, drop strings that are not queries: product-ID-like
strings (`b0` + 8 characters), digits only, and single characters. That's 26,516 terms and
0.05% of traffic, mostly single letters. Queries that *contain* a product ID (a copied title
plus ASIN) are real traffic and stay in.

**Strata are popularity thresholds, not ranks.** No tie-breaking is needed. We work on a small
table with one row per popularity value and cumulative traffic share. Each cut is the
popularity value where cumulative traffic first reaches the target, so achieved shares differ
slightly from the targets.

**Choosing the convention: look at what a draw would contain.** Three conventions compared:

| convention | head starts at popularity | head terms | typical head pick (p50) | tail |
|---|---|---|---|---|
| 50/80 | 51 | 559k | 101 | popularity ≤ 4 |
| 80/95 | 5 | 10.8M | 7 | popularity = 1 only |
| **thirds** | **340** | **80k** | **640** | popularity ≤ 9 |

A "head = first 50% of traffic" stratum is wide (559k terms). A uniform pick from it is
typically a popularity-100 query, which isn't what people mean by head. **Chosen: equal traffic
thirds.** Head is popularity ≥ 340 (80k terms, 0.2% of terms, 33.4% of traffic). Torso is
10–339 (3.46M terms, 8.7%, 33.4%). Tail is ≤ 9 (36.0M terms, 91%, 33.3%). The torso/tail
boundary at 10 also coincides with a natural break in the band table.

**Draw.** Uniform within each stratum, seeded and deterministic: rank by `md5(seed:term)`.
`random()` isn't repeatable under parallel execution, and `hash()` isn't promised stable across
DuckDB versions. 100 proposed per stratum plus 100 reserves, kept in rank order, so a rejected
candidate is replaced by the next rank instead of a re-draw. Each row carries `stratum`,
`stratum_size`, `inclusion_probability` (= 100 / stratum size), `n_words` and `esci_judgments`.
The script asserts that strata partition the population, that there are no duplicates and that
every candidate is within its stratum's bounds. Two runs produce identical CSVs.

ESCI judgment coverage of the proposed candidates: head 22/100, torso 1/100, tail 0/100. A
balanced case drawn from real traffic gets almost no judgments for free from ESCI. Torso and
tail candidates need judging (human or LLM). This is the strongest argument so far for
not building the case around the ESCI join.

Limits: September 2023 only (seasonal terms such as `halloween decorations` are inflated),
about a quarter of terms held out of the release, and "tail" means the tail of this filtered
release, not true Amazon tail.

## 2026-12-04 · 10. From script to app

The user asked for a tool, not a one-off list: a **local web app** that works on **any**
query file. Shape:
- `app/core.py` is the only sampling logic. The app, the batch script
  (`build_strata_candidates.py`) and the command line all call it. Running
  `python app/core.py recipe.json` reproduces an export byte for byte. This was checked against
  the script's CSV.
- `app/server.py` uses the standard library (`http.server`) plus DuckDB. No web framework is
  added. It listens on 127.0.0.1 only, because it reads any local path typed in.
- `app/index.html` is one page of plain JS, modelled on the PDF's "Build a query set" mock-up.
  Controls: cut sliders with presets, method, size, allocation, seed, and documents per query
  for the budget. It shows three bars (unique queries, traffic, sample), the strata table, the
  candidates with reserves, and CSV and recipe export or import.

**The recipe is the unit of reproducibility.** It holds the source (path, columns, junk rule),
the cuts, the method, size, seed and allocation. On export it also records the population
summary (unique queries, total frequency). A re-run refuses to proceed if the input file has
changed.

**Methods and inclusion probabilities**
- Stratified: uniform within each stratum. π = n_h / N_h. The 2× reserves are ranked by
  `md5(seed:query)`. Quotas use the largest remainder, so they sum to the requested size. A
  stratum smaller than its quota is taken whole, with a note.
- PPS: **systematic πps in random order.** Queries with n·f/W ≥ 1 are taken with certainty
  (iteratively, largest first). The rest are ordered by the seeded md5 key and selected at
  regular intervals of W'/n' along cumulative frequency, from a start point derived from the
  seed. This gives *exact* inclusion probabilities π = n·f/W, which a Horvitz–Thompson estimate
  needs. The PDF stresses this; ordinary weighted sampling without replacement only gives π
  approximately. No reserves for PPS.
- Uniform: π = n/N, with reserves. Top N: deterministic, no π, and the app says so.

**Tests** (`tests/test_core.py`, synthetic Zipf population): strata partition the population;
exact quotas; a stratum too small for its quota is reported; determinism and sensitivity to the
seed; PPS picks exactly n with certainty units. **Empirically, over 300 seeds, each query's pick
rate matches its π** (within 0.08). Changed input is detected. Two wrong test assumptions were
fixed along the way, not the code: a Zipf head can be smaller than its quota, and a top query
is a certainty unit only once n·f/W ≥ 1.

**Junk rule narrowed.** The first rule excluded product-ID-like strings and digit-only queries.
The user pointed out that people do search by product IDs (and EANs, model numbers). Now only
single-character strings are excluded (28 terms on AmazonQAC).

Performance on the 39.6M-query AmazonQAC population: load 1.5 s. First draw for a seed 6 s
(md5 of every query), then 1–2 s per change. PPS 8 s.

## 2026-12-04 · 11. Making the app responsive

First user report: *"I change selection in left sidebar and nothing changes on the right."*
The cause was a slow server, not broken wiring. Every draw re-sorted all 39.6M queries by
`md5(seed:query)` (3–10 s). The page fired a request on every slider movement, and they queued
behind the single DuckDB lock.

Fixes:
- **Sort once per seed.** When the seed changes, the population table is rebuilt in seed order
  with two extra columns: `g` (position) and `cum` (running traffic total). After that:
  - stratified and uniform draws are `ORDER BY g LIMIT k`, per stratum (top-N, no full sort);
  - Top N and the PPS certainty check filter first to `freq >= v`, where v comes from the
    small table of popularity values;
  - PPS reuses `cum`, minus the certainty units met so far (an ASOF join against a tiny
    table).
- Output is byte-identical to before (checked against the committed CSV); tests pass.

| Change | Before | After |
|---|---|---|
| size / allocation / cuts (stratified, uniform) | 3–10 s | 0.01 s |
| Top N | ~2 s | 0.01 s |
| PPS | 8–10 s | 2–3 s |
| new seed (first draw) | ~6 s | 2.5–4 s |

- **Explicit Apply** (user request). Controls only update their labels and highlight the Apply
  button. Apply shows a spinner, disables itself and dims the results while the request runs,
  so requests can't pile up.

Interface additions requested along the way:
- a "what head / torso / tail mean here" card, with this population's numbers and example
  queries;
- per-stratum counts on the candidate tabs ("Head · 100 + 100 reserve");
- sortable columns, for display only (the CSV keeps the seeded order so reserves stay fair);
- a collapsed "What is a recipe?" explainer.

## 2026-12-04 · 12. Demo example and the adult-query filter

`example/` holds a 2,000-query stratified set (cuts 33/67, allocation 0.33/0.33/0.34, seed 42)
for demos, with a README covering the data, columns, recipe and licences. It also has the
CDLA-Permissive-2.0 text, because that licence requires the text to travel with shared data
(§2.1).

**Adult filter.** The user asked for adult content to be filtered out. It's an eligibility rule
applied *before* stratification, like the single-character rule, so strata and inclusion
probabilities stay correct. It is not a post-hoc deletion from the sample. It is a recipe
option, `source.exclude_adult`. The default is off, so older recipes (`cases/`) reproduce
byte for byte; the app's checkbox defaults to on.

Building the keyword list on the full population:
- **AmazonQAC already removed the explicit words.** `sex`, `porn`, `sexy`, `penis`,
  `sex toy` and `cock ring` match **0** terms. What remains are product names: dildo (1.2k
  terms), vibrator (1.8k), BDSM, bondage, butt plug, fleshlight, strap-on, condoms (4.2k),
  lingerie (14k).
- **Ambiguous words cause false positives and are only used in phrases.** Most queries with
  `nude` (nude heels, nude lipstick), `naked` (naked juice), `kinky` (kinky curly wig),
  `lube` (bike chain lube), `fetish` (Milani "fruit fetish" lip oil) and `orgasm` (NARS
  "orgasm" blush) are harmless. Each is matched only inside adult phrases such as "anal lube",
  "edible lube" or "fetish wear".
- Result: **27,360 terms, 0.07% of traffic**. A random sample of 60 matches was about 95%
  correct. Wrong catches include "frequency vibrator", "rubber helmet condom" and "silicone
  lube automotive". It's a keyword list, not a classifier, and is marked as such in the code.
- The first version missed "lube edible", which a scan of the example set found. That led to
  adding the lubricant phrasings. Ordinary underwear (bras, thongs, panties) is kept on
  purpose.

