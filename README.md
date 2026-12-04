# QueryAtlas
Mapping and understanding the query landscape

## App: build a query set

```sh
.venv/bin/python app/server.py          # then open http://127.0.0.1:8765
```

Point it at any CSV/Parquet file with a query column (and optionally a frequency column; without
one, each row counts as one search). It shows head / torso / tail by traffic share, draws a seeded
sample (stratified, traffic-weighted PPS, uniform, Top N), previews the distribution and judging
budget, and exports the candidates as CSV plus a JSON recipe. A recipe reproduces the same CSV:

```sh
.venv/bin/python app/core.py cases/candidates-seed42.recipe.json -o queryset.csv
.venv/bin/python tests/test_core.py     # self-checks of the sampling logic
```

## Reproduce the dataset

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/fetch_esci.py                  # ESCI parquet -> data/raw/esci/
.venv/bin/python scripts/build_qac_population.py        # AmazonQAC term population -> data/qac/population.parquet (~7 GB streamed)
.venv/bin/python scripts/report_population.py           # -> docs/population-stats.md, data/joined/qac_esci.parquet
.venv/bin/python scripts/fetch_qac_files.py 0 1 2 --test  # 3 full train files + test split (~9 GB) -> data/raw/qac/
.venv/bin/python scripts/check_qac_anomalies.py         # -> docs/qac-anomalies.md
.venv/bin/python scripts/build_strata_candidates.py --seed 42 --per-stratum 100  # -> docs/strata.md, cases/candidates-seed42.csv + .recipe.json
```

How it was built and what was found: [docs/build-log.md](docs/build-log.md).

Data sources: [AmazonQAC](https://huggingface.co/datasets/amazon/AmazonQAC) (CDLA-Permissive-2.0),
[Amazon ESCI](https://github.com/amazon-science/esci-data) (Apache-2.0). Raw data is not redistributed here;
`cases/` holds small derived candidate lists (AmazonQAC queries and popularity, CDLA-Permissive-2.0).
