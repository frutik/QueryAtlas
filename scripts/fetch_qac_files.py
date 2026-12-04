"""Download whole AmazonQAC parquet files to data/raw/qac/ (one HTTP request each).

Used for checks that need all columns. Remote range reads (DuckDB httpfs) hit
HF's anonymous rate limit (3000 resolver requests / 5 min) quickly.

Usage: python scripts/fetch_qac_files.py [train-part-index ...] [--test]
       python scripts/fetch_qac_files.py 0 1 --test
"""
import json
import pathlib
import sys
import urllib.request

API = "https://huggingface.co/api/datasets/amazon/AmazonQAC/tree/main"
RESOLVE = "https://huggingface.co/datasets/amazon/AmazonQAC/resolve/main"
OUT = pathlib.Path("data/raw/qac")


def listing(split):
    with urllib.request.urlopen(f"{API}/{split}") as r:
        return sorted((x["path"], x["size"]) for x in json.load(r) if x["path"].endswith(".parquet"))


def fetch(path, size, dst):
    if dst.exists() and dst.stat().st_size == size:
        print(f"{dst} already complete")
        return
    tmp = dst.with_suffix(".tmp")
    urllib.request.urlretrieve(f"{RESOLVE}/{path}", tmp)
    assert tmp.stat().st_size == size, f"{path}: got {tmp.stat().st_size}, expected {size}"
    tmp.rename(dst)
    print(f"{dst} {size:,} bytes")


def main(args):
    OUT.mkdir(parents=True, exist_ok=True)
    if "--test" in args:
        path, size = listing("test")[0]
        fetch(path, size, OUT / "test.parquet")
    train = listing("train")
    for i in (int(a) for a in args if a != "--test"):
        path, size = train[i]
        fetch(path, size, OUT / f"train-{i:05d}.parquet")


if __name__ == "__main__":
    main(sys.argv[1:])
