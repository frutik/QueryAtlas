"""Build the AmazonQAC query population: one row per unique final_search_term.

Reads only final_search_term + popularity from the remote HF parquet files
(~7 GB of 59 GB), aggregates each file to data/qac/parts/, then merges into
data/qac/population.parquet with columns:
  term       final search term (already lowercased/trimmed upstream)
  popularity per-term occurrence count before AmazonQAC's filtering (constant per term)
  n_rows     search events for the term kept in the released train split

Resumable: finished parts are skipped. Usage: python scripts/build_qac_population.py
"""
import json
import pathlib
import urllib.request

import duckdb

REPO = "https://huggingface.co/datasets/amazon/AmazonQAC"
OUT = pathlib.Path("data/qac")
PARTS = OUT / "parts"


def train_files():
    with urllib.request.urlopen(f"https://huggingface.co/api/datasets/amazon/AmazonQAC/tree/main/train") as r:
        return sorted(x["path"] for x in json.load(r) if x["path"].endswith(".parquet"))


def main():
    PARTS.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; SET http_retries=10; SET http_retry_wait_ms=2000")
    files = train_files()
    for i, path in enumerate(files):
        dst = PARTS / f"{i:05d}.parquet"
        if dst.exists():
            continue
        tmp = dst.with_suffix(".tmp")
        con.execute(f"""
            COPY (SELECT final_search_term AS term, count(*) AS n_rows,
                         min(popularity) AS min_pop, max(popularity) AS max_pop
                  FROM '{REPO}/resolve/main/{path}' GROUP BY 1)
            TO '{tmp}' (FORMAT parquet)""")
        tmp.rename(dst)  # only complete parts count as done
        print(f"[{i + 1}/{len(files)}] {path}", flush=True)

    con.execute(f"""
        COPY (SELECT term, max(max_pop) AS popularity, sum(n_rows)::BIGINT AS n_rows,
                     min(min_pop) <> max(max_pop) AS pop_inconsistent
              FROM '{PARTS}/*.parquet' GROUP BY 1)
        TO '{OUT}/population.parquet' (FORMAT parquet)""")
    s = con.sql(f"""SELECT count(*) terms, sum(n_rows) rows, count(*) FILTER (pop_inconsistent) inconsistent
                    FROM '{OUT}/population.parquet'""").fetchall()[0]
    print(f"terms={s[0]:,} rows={s[1]:,} pop_inconsistent={s[2]:,}")
    # Dataset card: 395M train samples, 40M unique search terms.
    assert 390e6 < s[1] < 400e6, "row total does not match the dataset card (395M)"


if __name__ == "__main__":
    main()
