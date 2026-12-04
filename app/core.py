"""QueryAtlas core: load a query population, define head/torso/tail, draw seeded samples.

A *recipe* (JSON) fully describes a sample; the same recipe always gives the same CSV:
  python app/core.py recipe.json -o case.csv

Recipe:
  {"source":   {"path": "...", "query_col": "query", "freq_col": "frequency" | null, "exclude_junk": true,
                "exclude_adult": true},   # optional, default false
   "strata":   {"cut_head": 0.3333, "cut_torso": 0.6667},
   "sampling": {"method": "stratified" | "pps" | "uniform" | "topn", "size": 300, "seed": 42,
                "allocation": {"head": 0.3333, "torso": 0.3333, "tail": 0.3334}},
   "population": {...}}   # filled in on export; checked on re-run so a changed input file is detected

Strata are frequency thresholds chosen so head/torso/tail cover ~cut_head / ~cut_torso of cumulative
traffic. Random draws rank queries by md5("<seed>:<query>"): stable across runs, threads and versions.
"""
import argparse
import csv
import hashlib
import io
import json
import math
import pathlib
import sys

import duckdb

STRATA = ("head", "torso", "tail")
METHODS = ("stratified", "pps", "uniform", "topn")
# Not a search intent: single characters (abandoned typing). Product ids, EANs and model numbers
# are real searches and stay in.
JUNK = "length(query) < 2"
# Adult / sexual-product queries, for demo-safe sets. Matched on the lowercased query.
# shortcut: keyword list (~95% precise on AmazonQAC, catches e.g. "frequency vibrator" too), not a classifier;
# swap for a classifier if sets are published widely or the input is not English.
ADULT = (r"regexp_matches(lower(query), '\b(dildos?|vibrators?|bdsm|bondage|butt ?plugs?|fleshlights?|masturbat\w*"
         r"|strap ?ons?|erotic\w*|condoms?|lingerie|sex toys?|adult toys?|cock rings?|nipple clamps?"
         r"|fetish (wear|mask|lingerie|gear|outfit|clothing|toys?)|anal (plugs?|beads|toys?|vibrators?|trainers?|training|lube|sex)"
         r"|orgasm (gel|cream|oil)|(personal|anal|water based|edible|flavou?red|silicone) lub\w*"
         r"|lub\w* (edible|flavou?red|for (women|men|couples|sex)))\b')")
QUERY_GUESS = ("query", "term", "search_term", "final_search_term", "keyword", "q")
FREQ_GUESS = ("frequency", "popularity", "count", "freq", "searches", "n")


def _ident(name):
    return '"' + name.replace('"', '""') + '"'


def _str(s):
    return "'" + str(s).replace("'", "''") + "'"


def _path(path):
    p = pathlib.Path(path).expanduser()
    if not p.is_file() or p.suffix.lower() not in (".csv", ".parquet", ".tsv"):
        raise ValueError(f"not a CSV/TSV/Parquet file: {p}")
    return str(p)


def inspect(con, path):
    """Columns of a file plus best guesses for the query and frequency columns."""
    cols = con.sql(f"SELECT * FROM {_str(_path(path))} LIMIT 0").columns
    low = {c.lower(): c for c in cols}
    guess = lambda names: next((low[n] for n in names if n in low), None)
    return {"columns": cols, "query_col": guess(QUERY_GUESS) or cols[0], "freq_col": guess(FREQ_GUESS)}


class Population:
    """One loaded query population (one row per unique query) on a DuckDB connection."""

    def __init__(self, con, source):
        self.con, self.source = con, source
        path, q = _path(source["path"]), _ident(source["query_col"])
        f = source.get("freq_col")
        freq = f"sum({_ident(f)})" if f else "count(*)"  # no frequency column: one row = one search
        con.execute(f"""CREATE OR REPLACE TABLE pop AS
            SELECT trim({q}::VARCHAR) AS query, {freq}::BIGINT AS freq FROM {_str(path)}
            WHERE {q} IS NOT NULL AND trim({q}::VARCHAR) <> '' GROUP BY 1 HAVING {freq} > 0""")
        junk = con.sql(f"SELECT count(*), coalesce(sum(freq), 0) FROM pop WHERE {JUNK}").fetchall()[0]
        if source.get("exclude_junk", True):
            con.execute(f"DELETE FROM pop WHERE {JUNK}")
        adult = con.sql(f"SELECT count(*), coalesce(sum(freq), 0) FROM pop WHERE {ADULT}").fetchall()[0]
        if source.get("exclude_adult", False):  # default off: older recipes reproduce unchanged
            con.execute(f"DELETE FROM pop WHERE {ADULT}")
        n, total = con.sql("SELECT count(*), sum(freq) FROM pop").fetchall()[0]
        if not n:
            raise ValueError("no queries left after loading")
        self.info = {"unique_queries": n, "total_frequency": int(total),
                     "junk_queries": junk[0], "junk_frequency": int(junk[1]),
                     "junk_excluded": bool(source.get("exclude_junk", True)),
                     "adult_queries": adult[0], "adult_frequency": int(adult[1]),
                     "adult_excluded": bool(source.get("exclude_adult", False))}
        # One row per frequency value with cumulative traffic share from the top: all strata maths runs here.
        con.execute("""CREATE OR REPLACE TABLE byval AS
            SELECT freq, count(*) AS queries, sum(freq) AS traffic,
                   sum(sum(freq)) OVER (ORDER BY freq DESC) / sum(sum(freq)) OVER () AS cum_share
            FROM pop GROUP BY freq""")
        self._seed = None

    # ---- strata -------------------------------------------------------------------------------
    def thresholds(self, cut_head, cut_torso):
        if not 0 < cut_head < cut_torso < 1:
            raise ValueError("need 0 < head cut < torso cut < 1")
        t = [self.con.sql(f"SELECT max(freq) FROM byval WHERE cum_share >= {c}").fetchall()[0][0]
             for c in (cut_head, cut_torso)]
        return int(t[0]), int(t[1])

    @staticmethod
    def stratum_sql(t_head, t_torso, col="freq"):
        return f"CASE WHEN {col} >= {t_head} THEN 'head' WHEN {col} >= {t_torso} THEN 'torso' ELSE 'tail' END"

    def strata(self, cut_head, cut_torso):
        t_head, t_torso = self.thresholds(cut_head, cut_torso)
        return {"t_head": t_head, "t_torso": t_torso, "strata": self.strata_by_threshold(t_head, t_torso)}

    def strata_by_threshold(self, t_head, t_torso):
        rows = self.con.sql(f"""
            SELECT {self.stratum_sql(t_head, t_torso)} AS s, min(freq), max(freq), sum(queries), sum(traffic)
            FROM byval GROUP BY s""").fetchall()
        by = {r[0]: r for r in rows}
        n, total = self.info["unique_queries"], self.info["total_frequency"]
        out = []
        for s in STRATA:
            r = by.get(s)
            out.append({"stratum": s, "freq_min": r[1] if r else None, "freq_max": r[2] if r else None,
                        "queries": int(r[3]) if r else 0, "query_share": (int(r[3]) / n) if r else 0.0,
                        "traffic_share": (int(r[4]) / total) if r else 0.0})
        return out

    # ---- sampling -----------------------------------------------------------------------------
    def _keys(self, seed):
        """Order the population by md5("<seed>:<query>") once per seed: g = position in that order,
        cum = running traffic total along it. Every random draw for this seed then reads these columns
        instead of re-sorting 40M rows."""
        if self._seed != seed:
            key = f"md5({_str(f'{seed}:')} || query), query"
            self.con.execute(f"""CREATE OR REPLACE TABLE pop AS
                SELECT query, freq, row_number() OVER (ORDER BY {key}) AS g,
                       sum(freq) OVER (ORDER BY {key} ROWS UNBOUNDED PRECEDING) AS cum
                FROM pop ORDER BY g""")
            self._seed = seed

    def _top(self, n):
        """WHERE clause keeping only queries that can be among the n most frequent (avoids sorting all rows)."""
        v = self.con.sql(f"""SELECT max(freq) FROM (SELECT freq, sum(queries) OVER (ORDER BY freq DESC) AS c FROM byval)
                             WHERE c >= {n}""").fetchall()[0][0]
        return f"freq >= {v or 0}"

    @staticmethod
    def allocate(size, allocation):
        """Split size over strata by share; largest remainder so the parts sum to size exactly."""
        total = sum(allocation.get(s, 0) for s in STRATA)
        if total <= 0:
            raise ValueError("allocation shares must sum to more than 0")
        raw = {s: size * allocation.get(s, 0) / total for s in STRATA}
        n = {s: math.floor(v) for s, v in raw.items()}
        for s in sorted(STRATA, key=lambda s: (raw[s] - n[s], -STRATA.index(s)), reverse=True)[: size - sum(n.values())]:
            n[s] += 1
        return n

    def sample(self, sampling, t_head, t_torso):
        method, size, seed = sampling["method"], int(sampling["size"]), int(sampling["seed"])
        if method not in METHODS:
            raise ValueError(f"unknown method {method}")
        if size < 1:
            raise ValueError("size must be >= 1")
        stratum = self.stratum_sql(t_head, t_torso)
        N = self.info["unique_queries"]
        notes = []
        if method == "topn":
            sql = f"""SELECT query, freq, {stratum} AS stratum, row_number() OVER (ORDER BY freq DESC, query) AS rank,
                             true AS proposed, NULL::DOUBLE AS inclusion_probability
                      FROM pop WHERE {self._top(size)} ORDER BY freq DESC, query LIMIT {size}"""
            notes.append("Top N is deterministic, not a probability sample: no inclusion probabilities.")
        elif method == "uniform":
            self._keys(seed)
            sql = f"""SELECT query, freq, {stratum} AS stratum, row_number() OVER (ORDER BY g) AS rank,
                             row_number() OVER (ORDER BY g) <= {size} AS proposed,
                             least(1.0, {size} / {N}) AS inclusion_probability
                      FROM (SELECT * FROM pop ORDER BY g LIMIT {2 * size}) ORDER BY g"""
        elif method == "stratified":
            self._keys(seed)
            alloc = self.allocate(size, sampling.get("allocation") or {s: 1 for s in STRATA})
            sizes = {x["stratum"]: x["queries"] for x in self.strata_by_threshold(t_head, t_torso)}
            for s in STRATA:
                if alloc[s] > sizes[s]:
                    notes.append(f"{s}: asked {alloc[s]}, stratum has only {sizes[s]}; took all.")
            # Per stratum: first 2·quota queries in seed order (top-N on g, no full sort).
            parts = [f"""(SELECT query, freq, '{s}' AS stratum, g, {alloc[s]} AS a, {sizes[s]} AS n_h
                          FROM pop WHERE {stratum} = '{s}' ORDER BY g LIMIT {2 * alloc[s]})"""
                     for s in STRATA if alloc[s] > 0]
            sql = f"""SELECT query, freq, stratum, rank, rank <= a AS proposed, least(1.0, a / n_h) AS inclusion_probability
                      FROM (SELECT *, row_number() OVER (PARTITION BY stratum ORDER BY g) AS rank
                            FROM ({" UNION ALL ".join(parts)}))
                      ORDER BY CASE stratum WHEN 'head' THEN 1 WHEN 'torso' THEN 2 ELSE 3 END, rank"""
        else:  # pps
            sql = self._pps_sql(size, seed, stratum)
            notes.append("PPS = systematic πps sampling in random order: exact inclusion probabilities "
                         "π = n·freq/total (capped at 1, taken with certainty). No reserves.")
        cols = ("query", "frequency", "stratum", "rank", "proposed", "inclusion_probability")
        rows = [dict(zip(cols, r)) for r in self.con.sql(sql).fetchall()]
        for r in rows:
            r["n_words"] = len(r["query"].split())
        return {"rows": rows, "notes": notes, "proposed": sum(r["proposed"] for r in rows)}

    def _pps_sql(self, size, seed, stratum):
        size = min(size, self.info["unique_queries"])
        self._keys(seed)
        # Certainty units: queries whose n·freq/W >= 1 are taken outright (iteratively, largest first).
        top = self.con.sql(f"SELECT g, freq FROM pop WHERE {self._top(size)} ORDER BY freq DESC, query LIMIT {size}").fetchall()
        n_rem, w_rem, certain = size, self.info["total_frequency"], []
        for g, f in top:
            if n_rem and n_rem * f / w_rem >= 1:
                certain, n_rem, w_rem = certain + [(g, f)], n_rem - 1, w_rem - f
            else:
                break
        k = w_rem / n_rem if n_rem else 1.0
        start = int(hashlib.md5(f"{seed}:pps-start".encode()).hexdigest(), 16) / 2**128 * k
        # Running total over the non-certain queries = cum minus the certain queries met so far.
        cc, adj = [], 0
        for g, f in sorted(certain):
            adj += f
            cc.append(f"({g}, {adj})")
        rest = "SELECT query, freq, g, cum AS cr FROM pop"
        if cc:
            self.con.execute(f"CREATE OR REPLACE TEMP TABLE cc AS SELECT * FROM (VALUES {','.join(cc)}) t(g, adj)")
            rest = """SELECT p.query, p.freq, p.g, p.cum - coalesce(c.adj, 0) AS cr
                      FROM pop p ASOF LEFT JOIN cc c ON p.g >= c.g WHERE p.g NOT IN (SELECT g FROM cc)"""
        certain_sql = f"SELECT query, freq, g, 1.0 AS pi FROM pop WHERE g IN ({','.join(str(g) for g, _ in certain)})" \
            if certain else "SELECT query, freq, g, 1.0 AS pi FROM pop WHERE false"
        return f"""
            WITH sel AS (SELECT query, freq, g, {n_rem} * freq / {w_rem} AS pi FROM ({rest})
                         WHERE {n_rem} > 0 AND floor((cr - {start}) / {k}) > floor((cr - freq - {start}) / {k}))
            SELECT query, freq, {stratum} AS stratum, row_number() OVER (ORDER BY pi = 1.0 DESC, g) AS rank,
                   true AS proposed, pi AS inclusion_probability
            FROM ({certain_sql} UNION ALL SELECT * FROM sel) ORDER BY rank"""

def run(recipe, con=None, pop=None):
    """Execute a recipe. Returns (population, strata, sample). Reuses `pop` if it matches the source."""
    con = con or duckdb.connect()
    if pop is None or pop.source != recipe["source"]:
        pop = Population(con, recipe["source"])
    expected = recipe.get("population")
    if expected and {k: expected[k] for k in ("unique_queries", "total_frequency")} != \
            {k: pop.info[k] for k in ("unique_queries", "total_frequency")}:
        raise ValueError(f"input file changed since the recipe was made: {expected} vs {pop.info}")
    st = pop.strata(recipe["strata"]["cut_head"], recipe["strata"]["cut_torso"])
    return pop, st, pop.sample(recipe["sampling"], st["t_head"], st["t_torso"])


def to_csv(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["query", "frequency", "stratum", "rank", "proposed",
                                        "inclusion_probability", "n_words"], lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def main(argv):
    ap = argparse.ArgumentParser(description="Run a QueryAtlas recipe and write the sampled queries as CSV.")
    ap.add_argument("recipe")
    ap.add_argument("-o", "--out", help="output CSV (default: stdout)")
    a = ap.parse_args(argv)
    _, _, sample = run(json.loads(pathlib.Path(a.recipe).read_text()))
    text = to_csv(sample["rows"])
    if a.out:
        pathlib.Path(a.out).write_text(text)
    else:
        sys.stdout.write(text)
    for n in sample["notes"]:
        print(n, file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
