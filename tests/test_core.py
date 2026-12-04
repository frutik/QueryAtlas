"""Self-checks for app/core.py on a synthetic Zipf-like population. Run: python tests/test_core.py"""
import pathlib
import sys
import tempfile

import duckdb

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "app"))
import core  # noqa: E402

tmp = pathlib.Path(tempfile.mkdtemp()) / "pop.csv"
lines = ["query,frequency"] + [f"query {i},{max(1, 100000 // i)}" for i in range(1, 20001)] + ["x,5", "b07xyz1234,40", "Clear Dildo,3"]
tmp.write_text("\n".join(lines))

src = {"path": str(tmp), "query_col": "query", "freq_col": "frequency", "exclude_junk": True}
recipe = {"source": src, "strata": {"cut_head": 1 / 3, "cut_torso": 2 / 3},
          "sampling": {"method": "stratified", "size": 300, "seed": 42,
                       "allocation": {"head": 1, "torso": 1, "tail": 1}}}

assert core.inspect(duckdb.connect(), tmp) == {"columns": ["query", "frequency"], "query_col": "query", "freq_col": "frequency"}

pop, st, s = core.run(recipe)
assert pop.info["junk_queries"] == 1 and pop.info["unique_queries"] == 20002  # "x" dropped, product id kept
assert pop.info["adult_queries"] == 1 and not pop.info["adult_excluded"]  # adult filter is off by default
assert sum(x["queries"] for x in st["strata"]) == 20002
adult_pop = core.run({**recipe, "source": {**src, "exclude_adult": True}})[0]
assert adult_pop.info["unique_queries"] == 20001 and adult_pop.info["adult_excluded"]
assert adult_pop.con.sql("SELECT count(*) FROM pop WHERE query ILIKE '%dildo%'").fetchall()[0][0] == 0
assert not any(r for r in core.run({**recipe, "source": {**src, "exclude_adult": True}, "sampling": {"method": "uniform", "size": 20000, "seed": 1}})[2]["rows"] if "dildo" in r["query"].lower())
assert abs(sum(x["traffic_share"] for x in st["strata"]) - 1) < 1e-9

# Stratified: exact quotas, reserves, bounds, determinism, seed sensitivity.
assert s["proposed"] == 218 and s["notes"] == ["head: asked 100, stratum has only 18; took all."]
s = core.run({**recipe, "sampling": {**recipe["sampling"], "size": 30}})[2]
prop = [r for r in s["rows"] if r["proposed"]]
assert len(prop) == 30 and all(sum(r["stratum"] == x for r in prop) == 10 for x in core.STRATA)
assert len(s["rows"]) == 18 + 20 + 20  # 2x reserve, head capped at its 18 queries
for r in s["rows"]:
    lo = {"head": st["t_head"], "torso": st["t_torso"], "tail": 0}[r["stratum"]]
    hi = {"head": float("inf"), "torso": st["t_head"], "tail": st["t_torso"]}[r["stratum"]]
    assert lo <= r["frequency"] < hi or (r["stratum"] == "head" and r["frequency"] >= lo)
r30 = {**recipe, "sampling": {**recipe["sampling"], "size": 30}}
assert core.to_csv(core.run(r30)[2]["rows"]) == core.to_csv(s["rows"]), "not deterministic"
recipe2 = {**r30, "sampling": {**r30["sampling"], "seed": 7}}
assert core.to_csv(core.run(recipe2)[2]["rows"]) != core.to_csv(s["rows"]), "seed ignored"
assert core.Population.allocate(10, {"head": 1, "torso": 1, "tail": 1}) == {"head": 4, "torso": 3, "tail": 3}

# PPS: exactly n selected, certainty units have pi=1, inclusion probabilities over the population sum to n.
for n in (5, 50, 500):
    r = {**recipe, "sampling": {"method": "pps", "size": n, "seed": 42}}
    rows = core.run(r)[2]["rows"]
    assert len(rows) == n and len({x["query"] for x in rows}) == n, (n, len(rows))
    assert all(0 < x["inclusion_probability"] <= 1 for x in rows)
    top = max(x["frequency"] for x in rows)
    if n >= 50:  # n·f/W >= 1 for the top query (W ≈ 1.05M)
        assert top == 100000 and rows[0]["inclusion_probability"] == 1.0, "top query must be a certainty unit"

# PPS inclusion probabilities match empirical selection rates over many seeds.
hits, pis = {}, {}
for seed in range(300):
    pop, _, smp = core.run({**recipe, "sampling": {"method": "pps", "size": 20, "seed": seed}}, pop=pop)
    for x in smp["rows"]:
        hits[x["query"]] = hits.get(x["query"], 0) + 1
        pis[x["query"]] = x["inclusion_probability"]
for q in ("query 1", "query 3", "query 10", "query 30"):
    assert abs(hits[q] / 300 - pis[q]) < 0.08, (q, hits[q] / 300, pis[q])

# Uniform and Top N.
u = core.run({**recipe, "sampling": {"method": "uniform", "size": 100, "seed": 1}})[2]
assert u["proposed"] == 100 and len(u["rows"]) == 200
t = core.run({**recipe, "sampling": {"method": "topn", "size": 10, "seed": 1}})[2]
assert [x["query"] for x in t["rows"]][:2] == ["query 1", "query 2"]

# A changed input file is detected through the recorded population summary.
try:
    core.run({**recipe, "population": {"unique_queries": 1, "total_frequency": 1}})
    raise AssertionError("changed input not detected")
except ValueError:
    pass
print("ok")
