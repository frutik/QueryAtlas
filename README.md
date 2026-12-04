# QueryAtlas
Mapping and understanding the query landscape

## Reproduce the dataset

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/fetch_esci.py                  # ESCI parquet -> data/raw/esci/
.venv/bin/python scripts/build_qac_population.py        # AmazonQAC term population -> data/qac/population.parquet (~7 GB streamed)
.venv/bin/python scripts/report_population.py           # -> docs/population-stats.md, data/joined/qac_esci.parquet
.venv/bin/python scripts/fetch_qac_files.py 0 1 2 --test  # 3 full train files + test split (~9 GB) -> data/raw/qac/
.venv/bin/python scripts/check_qac_anomalies.py         # -> docs/qac-anomalies.md
```

How it was built and what was found: [docs/build-log.md](docs/build-log.md).

Data sources: [AmazonQAC](https://huggingface.co/datasets/amazon/AmazonQAC) (CDLA-Permissive-2.0),
[Amazon ESCI](https://github.com/amazon-science/esci-data) (Apache-2.0). Data is not redistributed here.
