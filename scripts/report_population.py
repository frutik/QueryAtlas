"""Measure the AmazonQAC population and its overlap with Amazon ESCI (US).

Inputs : data/qac/population.parquet (build_qac_population.py)
         data/raw/esci/examples.parquet (ESCI shopping_queries_dataset_examples)
Outputs: data/joined/qac_esci.parquet  one row per ESCI US query matched to QAC
         docs/population-stats.md       measured tables (no interpretation)
"""
import pathlib

import duckdb

from mdreport import Report

QAC = "data/qac/population.parquet"
ESCI = "data/raw/esci/examples.parquet"
JOINED = pathlib.Path("data/joined/qac_esci.parquet")
REPORT = pathlib.Path("docs/population-stats.md")

# Normalized join key: lowercase, trim, collapse internal whitespace.
NORM = "regexp_replace(lower(trim({})), '\\s+', ' ', 'g')"

con = duckdb.connect()
con.execute(f"CREATE VIEW qac AS SELECT *, {NORM.format('term')} AS key, len(string_split(term, ' ')) AS n_words FROM '{QAC}'")
con.execute(f"""CREATE TABLE esci AS
    SELECT query, {NORM.format('query')} AS key, min(split) AS split, count(*) AS n_judgments,
           count(*) FILTER (esci_label = 'E') AS n_e, count(*) FILTER (esci_label = 'S') AS n_s,
           count(*) FILTER (esci_label = 'C') AS n_c, count(*) FILTER (esci_label = 'I') AS n_i
    FROM '{ESCI}' WHERE product_locale = 'us' GROUP BY query""")
# Several raw terms may collapse to one key; aggregate QAC per key so the join is 1:1.
con.execute("""CREATE TABLE qac_key AS SELECT key, sum(popularity) AS popularity, sum(n_rows) AS n_rows,
               count(*) AS n_raw, any_value(n_words) AS n_words FROM qac GROUP BY key""")

rep = Report(con, "Population statistics", "scripts/report_population.py")
table = rep.table

table("AmazonQAC population", """
    SELECT count(*) unique_terms, sum(n_rows) search_events, sum(popularity) total_popularity,
           count(*) FILTER (pop_inconsistent) popularity_inconsistent,
           count(*) FILTER (popularity < 4) popularity_below_4,
           count(*) FILTER (n_rows = 1) terms_with_one_event
    FROM qac""")

table("Popularity and event-count quantiles", """
    SELECT unnest(['p0','p25','p50','p75','p90','p99','p99.9','max']) quantile,
           unnest(quantile_disc(popularity, [0,.25,.5,.75,.9,.99,.999,1])) popularity,
           unnest(quantile_disc(n_rows, [0,.25,.5,.75,.9,.99,.999,1])) n_rows
    FROM qac""")

for weight in ("popularity", "n_rows"):
    table(f"Traffic concentration (weight = {weight})", f"""
        WITH r AS (SELECT {weight} w, row_number() OVER (ORDER BY {weight} DESC, term) rk,
                          sum({weight}) OVER (ORDER BY {weight} DESC, term ROWS UNBOUNDED PRECEDING) cum FROM qac),
             t AS (SELECT sum(w) tot, count(*) n FROM r)
        SELECT 'top 100 terms' slice, max(cum) FILTER (rk <= 100) / any_value(tot) traffic_share FROM r, t
        UNION ALL SELECT 'top 1% terms', max(cum) FILTER (rk <= n * .01) / any_value(tot) FROM r, t
        UNION ALL SELECT 'top 10% terms', max(cum) FILTER (rk <= n * .10) / any_value(tot) FROM r, t
        UNION ALL SELECT 'terms for 50% traffic', min(rk) FILTER (cum >= tot * .5) / any_value(n) FROM r, t
        UNION ALL SELECT 'terms for 80% traffic', min(rk) FILTER (cum >= tot * .8) / any_value(n) FROM r, t
        UNION ALL SELECT 'terms for 95% traffic', min(rk) FILTER (cum >= tot * .95) / any_value(n) FROM r, t""",
          note="'terms for X% traffic' = fraction of unique terms needed to reach X% of total weight.")

table("Query length (words)", """
    SELECT least(n_words, 8) words_capped_8, count(*) terms, count(*) / sum(count(*)) OVER () term_share,
           sum(popularity) / sum(sum(popularity)) OVER () popularity_share
    FROM qac GROUP BY 1 ORDER BY 1""")

table("Normalization collisions", """
    SELECT (SELECT count(*) FROM qac) qac_raw, (SELECT count(*) FROM qac_key) qac_keys,
           (SELECT count(*) FROM qac_key WHERE n_raw > 1) qac_keys_multi_raw,
           (SELECT count(*) FROM esci) esci_raw, (SELECT count(DISTINCT key) FROM esci) esci_keys""")

table("ESCI US queries found in AmazonQAC", """
    SELECT e.split, count(*) esci_queries,
           count(q.term) exact_match, count(q.term) / count(*) exact_rate,
           count(k.key) normalized_match, count(k.key) / count(*) normalized_rate
    FROM esci e LEFT JOIN qac q ON q.term = e.query LEFT JOIN qac_key k ON k.key = e.key
    GROUP BY ROLLUP (e.split) ORDER BY e.split NULLS LAST""")

con.execute("""CREATE TABLE joined AS
    SELECT e.key, list(e.query ORDER BY e.query) esci_queries, min(e.split) split, sum(e.n_judgments) n_judgments,
           sum(n_e) n_e, sum(n_s) n_s, sum(n_c) n_c, sum(n_i) n_i,
           any_value(k.popularity) popularity, any_value(k.n_rows) n_rows, any_value(k.n_words) n_words
    FROM esci e JOIN qac_key k USING (key) GROUP BY e.key""")

table("AmazonQAC covered by the join", """
    SELECT count(*) matched_keys, count(*) / (SELECT count(*) FROM qac_key) term_share,
           sum(popularity) / (SELECT sum(popularity) FROM qac_key) popularity_share,
           sum(n_rows) / (SELECT sum(n_rows) FROM qac_key) event_share,
           sum(n_judgments) judgments
    FROM joined""")

table("Where matched queries sit in the QAC popularity distribution", """
    WITH b AS (SELECT key, popularity, CASE WHEN popularity = 1 THEN '1'
                    WHEN popularity < 4 THEN '2-3' WHEN popularity < 10 THEN '4-9'
                    WHEN popularity < 100 THEN '10-99' WHEN popularity < 1000 THEN '100-999'
                    WHEN popularity < 10000 THEN '1k-10k' ELSE '10k+' END band FROM qac_key)
    SELECT band popularity_band, count(*) qac_terms, sum(b.popularity) / (SELECT sum(popularity) FROM qac_key) traffic_share,
           count(j.key) matched, count(j.key) / count(*) match_rate,
           count(j.key) / (SELECT count(*) FROM joined) share_of_matched
    FROM b LEFT JOIN joined j USING (key) GROUP BY band ORDER BY min(b.popularity)""")

table("Popularity of matched queries vs full population", """
    SELECT 'qac population' set, quantile_disc(popularity, .5) p50, quantile_disc(popularity, .9) p90,
           quantile_disc(popularity, .99) p99, avg(n_words) avg_words FROM qac_key
    UNION ALL SELECT 'matched esci', quantile_disc(popularity, .5), quantile_disc(popularity, .9),
           quantile_disc(popularity, .99), avg(n_words) FROM joined""")

table("Judgments per matched query", """
    SELECT quantile_disc(n_judgments, .5) p50, quantile_disc(n_judgments, .9) p90, max(n_judgments) max,
           sum(n_e) / sum(n_judgments) e_share, sum(n_s) / sum(n_judgments) s_share,
           sum(n_c) / sum(n_judgments) c_share, sum(n_i) / sum(n_judgments) i_share
    FROM joined""")

table("Most popular matched queries", """
    SELECT key query, popularity, n_rows, n_judgments, split FROM joined ORDER BY popularity DESC, key LIMIT 15""")

table("Popular ESCI US queries missing from AmazonQAC (by judgment count)", """
    SELECT e.query, e.n_judgments, e.split FROM esci e ANTI JOIN qac_key k USING (key)
    ORDER BY e.n_judgments DESC, e.query LIMIT 10""")

JOINED.parent.mkdir(parents=True, exist_ok=True)
con.execute(f"COPY joined TO '{JOINED}' (FORMAT parquet)")
rep.write(REPORT)
print(f"wrote {REPORT} and {JOINED}")
