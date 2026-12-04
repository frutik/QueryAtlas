"""Head/torso/tail analysis of the AmazonQAC population and a proposed case, via the app's core.

Writes the recipe too, so the same candidates can be opened in the app or re-run with
`python app/core.py cases/candidates-seed42.recipe.json`.

Inputs : data/qac/population.parquet, data/joined/qac_esci.parquet
Outputs: docs/strata.md, cases/candidates-seed<SEED>.csv, cases/candidates-seed<SEED>.recipe.json
Usage  : python scripts/build_strata_candidates.py [--seed 42] [--per-stratum 100]
"""
import argparse
import json
import pathlib
import sys

import duckdb

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "app"))
import core  # noqa: E402
from mdreport import Report  # noqa: E402

JOINED = "data/joined/qac_esci.parquet"
CONVENTIONS = {"50/80": (0.50, 0.80), "thirds": (1 / 3, 2 / 3), "80/95": (0.80, 0.95)}
CHOSEN = "thirds"  # see docs/build-log.md step 9 for why

ap = argparse.ArgumentParser()
ap.add_argument("--seed", type=int, default=42)
ap.add_argument("--per-stratum", type=int, default=100)
args = ap.parse_args()

recipe = {"source": {"path": "data/qac/population.parquet", "query_col": "term", "freq_col": "popularity",
                     "exclude_junk": True},
          "strata": dict(zip(("cut_head", "cut_torso"), CONVENTIONS[CHOSEN])),
          "sampling": {"method": "stratified", "size": 3 * args.per_stratum, "seed": args.seed,
                       "allocation": {s: 1 for s in core.STRATA}}}
con = duckdb.connect()
pop, st, sample = core.run(recipe, con)
rep = Report(con, "Head / torso / tail strata", "scripts/build_strata_candidates.py")

rep.table("Eligibility", f"""SELECT {pop.info['junk_queries']} excluded_queries,
    {pop.info['junk_frequency'] / (pop.info['total_frequency'] + pop.info['junk_frequency'])} excluded_traffic_share""",
          note=f"Excluded before stratifying: `{core.JUNK}`. Product ids, EANs and model numbers are kept: "
               "people search by them.")

# What does a uniform pick from each stratum look like under each convention?
parts = []
for name, cuts in CONVENTIONS.items():
    th, tt = pop.thresholds(*cuts)
    parts.append(f"""SELECT '{name}' convention, {pop.stratum_sql(th, tt)} stratum, min(freq) pop_min, max(freq) pop_max,
        count(*) queries, sum(freq) / {pop.info['total_frequency']} traffic_share,
        quantile_disc(freq, .1) draw_p10, quantile_disc(freq, .5) draw_p50, quantile_disc(freq, .9) draw_p90
        FROM pop GROUP BY stratum""")
rep.table("Cut conventions compared", " UNION ALL ".join(parts) + " ORDER BY convention, pop_min DESC",
          note="Strata are popularity thresholds, so achieved traffic shares differ slightly from the targets. "
               "draw_p10/p50/p90 = popularity of a typical uniform pick within the stratum.")

con.execute(f"CREATE TABLE judged AS SELECT key AS query, n_judgments FROM '{JOINED}'")
th, tt = st["t_head"], st["t_torso"]
rep.table(f"Chosen strata ({CHOSEN}: head >= {th:,}, torso {tt:,}..{th - 1:,}, tail < {tt:,})", f"""
    SELECT {pop.stratum_sql(th, tt)} stratum, min(freq) pop_min, max(freq) pop_max, count(*) queries,
           count(*) / sum(count(*)) OVER () query_share, sum(freq) / sum(sum(freq)) OVER () traffic_share,
           avg(len(string_split(query, ' '))) avg_words, count(j.query) esci_judged, count(j.query) / count(*) judged_rate
    FROM pop LEFT JOIN judged j USING (query) GROUP BY stratum ORDER BY pop_min DESC""")

judged = dict(con.sql("SELECT query, n_judgments FROM judged").fetchall())
rows = [{**r, "esci_judgments": judged.get(r["query"], 0)} for r in sample["rows"]]
con.execute("CREATE TABLE cand AS SELECT * FROM (VALUES " + ",".join(
    f"({core._str(r['query'])}, {r['frequency']}, '{r['stratum']}', {r['rank']}, {r['proposed']}, {r['esci_judgments']})"
    for r in rows) + ") t(query, popularity, stratum, rank, proposed, esci_judgments)")
rep.table("Proposed candidates per stratum", """
    SELECT stratum, count(*) FILTER (proposed) proposed, count(*) FILTER (NOT proposed) reserve,
           quantile_disc(popularity, .5) FILTER (proposed) median_popularity,
           count(*) FILTER (proposed AND esci_judgments > 0) proposed_with_esci_judgments
    FROM cand GROUP BY stratum ORDER BY min(popularity) DESC""")
for s in core.STRATA:
    rep.table(f"First 15 {s} candidates", f"""
        SELECT rank, query, popularity, esci_judgments FROM cand WHERE stratum = '{s}' AND rank <= 15 ORDER BY rank""")

out = pathlib.Path(f"cases/candidates-seed{args.seed}.csv")
out.parent.mkdir(exist_ok=True)
out.write_text(core.to_csv(sample["rows"]))
out.with_suffix(".recipe.json").write_text(json.dumps({**recipe, "population": pop.info}, indent=2) + "\n")
rep.write(pathlib.Path("docs/strata.md"))
print(f"wrote docs/strata.md, {out}, {out.with_suffix('.recipe.json')}")
