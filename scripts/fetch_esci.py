"""Download Amazon ESCI (shopping_queries_dataset) parquet files to data/raw/esci/.

The GitHub raw URLs serve Git LFS pointer files (~130 bytes), so fetch from
media.githubusercontent.com and check the parquet magic bytes.
"""
import pathlib
import urllib.request

BASE = "https://media.githubusercontent.com/media/amazon-science/esci-data/main/shopping_queries_dataset"
OUT = pathlib.Path("data/raw/esci")

OUT.mkdir(parents=True, exist_ok=True)
for name in ("examples", "products"):
    dst = OUT / f"{name}.parquet"
    if not dst.exists():
        tmp = dst.with_suffix(".tmp")
        urllib.request.urlretrieve(f"{BASE}/shopping_queries_dataset_{name}.parquet", tmp)
        tmp.rename(dst)
    with open(dst, "rb") as f:
        assert f.read(4) == b"PAR1", f"{dst} is not parquet (LFS pointer?)"
    print(f"{dst} {dst.stat().st_size:,} bytes")
