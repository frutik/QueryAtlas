# Example: a balanced head / torso / tail query set

A ready-made evaluation query set produced with the QueryAtlas app: **2,000 real Amazon US search
queries**, about a third each from the head, torso and tail of search traffic, plus 2,000
reserve queries. Use it as a demo of what the app outputs, or as a starting point for a search
relevance case. The queries have no relevance judgments yet.

## Files

| File | What it is |
|---|---|
| `queryset-stratified-2000-seed42.csv` | The query set: 2,000 proposed queries + 2,000 reserves (4,000 rows) |
| `queryset-stratified-2000-seed42.recipe.json` | The exact settings that produced the CSV ([what is a recipe](#the-recipe)) |
| `LICENSE-DATA.txt` | Licence of the data in this folder (CDLA-Permissive-2.0, see [Licences](#licences)) |

## Where the queries come from

The source is [AmazonQAC](https://huggingface.co/datasets/amazon/AmazonQAC), a public dataset of
US Amazon search logs from September 2023, published by Amazon. We reduced it to one row per
unique search term with its `popularity` (how often it was searched): **39.6M unique queries**.
Two filters were applied before sampling:
- **Single-character queries** (28) were removed. They're abandoned typing, not searches.
- **Adult queries** (27,360, 0.07% of searches) were removed with a keyword list: sex toys,
  BDSM, condoms, sexual lubricants, lingerie and similar. It's a keyword match, not a
  classifier. A few harmless queries are removed too (e.g. "silicone lube automotive"), and
  ordinary underwear (bras, thongs) and colour words ("nude heels") are kept on purpose. The
  list is `ADULT` in [`app/core.py`](../app/core.py).

That leaves **39,561,586 queries**. How the population was built and checked is in
[`docs/build-log.md`](../docs/build-log.md).

Known limits of the source, measured in the build log:
- One month only, so seasonal queries (Halloween, back to school) are inflated.
- About a quarter of all search terms were held out of the published data by its authors,
  popular ones included, so any particular query may be missing.
- "Tail" means the tail of this filtered release, not Amazon's true long tail.

## How the queries were chosen

1. **Head / torso / tail.** Queries are ranked from most to least searched, and the cuts are
   placed where cumulative traffic reaches 33% and 67%:

   | Stratum | Searched (times) | Unique queries | % of queries | % of all searches |
   |---|---|---|---|---|
   | Head | 353 – 179,976 | 77,014 | 0.2% | 33.0% |
   | Torso | 9 – 352 | 4,080,996 | 10.3% | 35.4% |
   | Tail | 1 – 8 | 35,403,576 | 89.5% | 31.6% |

   The torso holds slightly more than a third of traffic because many queries share the
   boundary value of 9 searches. A stratum boundary can't split queries with the same count.
2. **Allocation:** 33% / 33% / 34% of 2,000, which gives **660 head, 660 torso and 680 tail**
   queries. Median popularity of the picked queries: 669 (head), 14 (torso), 2 (tail).
3. **Draw:** within each stratum, queries are taken in a random order fixed by seed 42 (an MD5
   hash of `"42:<query>"`). Every query in a stratum has the same chance of being picked. The
   same seed always gives the same list.

Examples: *thanksgiving decor*, *plaid pants for men* (head); *suede cleaner kit for shoes*,
*lumecube light* (torso); *fiskars designer folding scissors*, *potion bottles for drinks
plastic* (tail).

## CSV columns

| Column | Meaning |
|---|---|
| `query` | The search term, lowercased as published by AmazonQAC |
| `frequency` | AmazonQAC `popularity`: how many times the term was searched in September 2023 |
| `stratum` | `head`, `torso` or `tail` |
| `rank` | Position in the seeded random order within the stratum |
| `proposed` | `True` for the selected queries (rank ≤ quota). `False` rows are reserves: if you reject a proposed query, take the next reserve of the same stratum. |
| `inclusion_probability` | Chance this query had of being selected (quota ÷ queries in the stratum). Use 1 / this as its weight to estimate quality over all queries in the stratum. |
| `n_words` | Number of words in the query |

Rows are in seeded order (head, then torso, then tail, each by `rank`). Keep that order if
you use the reserves.

## The recipe

`queryset-stratified-2000-seed42.recipe.json` records every setting:

| Part | Records |
|---|---|
| `source` | Input file, query and frequency columns, whether single-character and adult queries were excluded (`exclude_junk`, `exclude_adult`) |
| `strata` | The head and torso cuts as shares of all searches (0.33, 0.67) |
| `sampling` | Method (stratified), size (2,000), seed (42), allocation (0.33 / 0.33 / 0.34) |
| `population` | Fingerprint of the input after filtering (39,561,586 queries, 324,358,302 searches). A re-run on a different file stops with an error. |

To reproduce the CSV byte for byte, build the population first (see the main
[README](../README.md)), then:

```sh
.venv/bin/python app/core.py example/queryset-stratified-2000-seed42.recipe.json -o queryset.csv
```

Or open the recipe in the app ("…or open a saved recipe").

## Licences

- **The data in this folder** (the queries and their frequencies in the CSV) is derived from
  AmazonQAC and shared under the **Community Data License Agreement – Permissive 2.0
  (CDLA-Permissive-2.0)**. The full text is in [`LICENSE-DATA.txt`](LICENSE-DATA.txt).
  The licence allows use, modification and sharing, commercial use included. Its one
  condition is that the licence text goes with the data whenever you share it. Keep
  `LICENSE-DATA.txt` with any copy of the CSV. Analysis results (statistics, charts, models)
  carry no conditions. The data comes "as is", with no warranty.
  Source: Everaert et al., *AmazonQAC: A Large-Scale, Naturalistic Query Autocomplete
  Dataset*, EMNLP 2024 Industry Track.
- **The code** that produced it (the app and scripts in this repository) is under the
  **MIT licence**, see [`LICENSE`](../LICENSE).
- **Amazon ESCI** (Apache-2.0) is used elsewhere in this repository for relevance judgments.
  None of its data is in this folder.
- AmazonQAC and ESCI are published by Amazon. This project is independent and not endorsed by
  Amazon.

These are real user searches. Adult queries were filtered out (see above); a keyword scan of the
result finds only ordinary underwear ("bra inserts push up", "plus size thongs high waisted")
and colour words ("nude slip knee length"). Nobody has read the whole list, so skim it before
showing it publicly.
