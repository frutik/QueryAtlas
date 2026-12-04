"""Data-quality checks on AmazonQAC that the population report raised.

Inputs : data/qac/population.parquet            (build_qac_population.py)
         data/raw/qac/train-*.parquet, test.parquet (fetch_qac_files.py 0 1 2 --test)
         data/raw/esci/examples.parquet          (fetch_esci.py)
Output : docs/qac-anomalies.md

Checks
 1. Terms are already normalized (lowercase, trimmed, single spaces)?
 2. n_rows / popularity ratio: some head terms have exactly 2x more events than popularity.
 3. Are the extra events duplicate copies of real events (same session, time, prefixes)?
 4. Popular ESCI queries absent from the train population: present in the test split?
 5. Time range of the downloaded train files.
"""
import pathlib

import duckdb

from mdreport import Report

POP = "data/qac/population.parquet"
TRAIN = "data/raw/qac/train-*.parquet"
TEST = "data/raw/qac/test.parquet"
ESCI = "data/raw/esci/examples.parquet"

con = duckdb.connect()
rep = Report(con, "AmazonQAC anomalies", "scripts/check_qac_anomalies.py")
n_files = len(list(pathlib.Path("data/raw/qac").glob("train-*.parquet")))

rep.table("1. Normalization of final_search_term", f"""
    SELECT count(*) terms,
           count(*) FILTER (term <> lower(term)) has_upper,
           count(*) FILTER (term <> trim(term)) untrimmed,
           count(*) FILTER (term LIKE '%  %') double_space,
           count(*) FILTER (term = '') empty
    FROM '{POP}'""")

rep.table("2. Events per unit of popularity (terms with popularity >= 1000)", f"""
    SELECT round(n_rows / popularity, 1) ratio, count(*) terms, sum(n_rows) events
    FROM '{POP}' WHERE popularity >= 1000 GROUP BY 1 ORDER BY terms DESC, ratio LIMIT 10""",
           note="ratio = n_rows (events in the release) / popularity (card: occurrences before filtering).")

rep.table("2b. Ratio buckets over the whole population", f"""
    SELECT CASE WHEN n_rows / popularity < 0.95 THEN 'a <0.95'
                WHEN n_rows / popularity <= 1.05 THEN 'b ~1'
                WHEN n_rows / popularity BETWEEN 1.95 AND 2.05 THEN 'c ~2'
                ELSE 'd other >1.05' END bucket,
           count(*) terms, sum(n_rows) events, sum(popularity) popularity
    FROM '{POP}' GROUP BY 1 ORDER BY 1""")

con.execute(f"""CREATE TABLE sample AS
    SELECT final_search_term term, hash(session_id, search_time, prefixes) ev, search_time, filename
    FROM read_parquet('{TRAIN}', filename = true)""")
con.execute(f"""CREATE TABLE dup AS
    SELECT term, ev, count(*) copies, count(DISTINCT filename) files
    FROM sample GROUP BY term, ev""")
con.execute(f"""CREATE TABLE cls AS
    SELECT term, CASE WHEN n_rows / popularity BETWEEN 1.95 AND 2.05 THEN 'doubled (~2x)'
                      WHEN n_rows / popularity BETWEEN 0.95 AND 1.05 THEN 'normal (~1x)' ELSE 'other' END cls
    FROM '{POP}' WHERE popularity >= 1000""")

rep.table(f"3. Duplicate events in {n_files} downloaded train files (head terms, popularity >= 1000)", """
    SELECT cls, count(DISTINCT term) terms, sum(copies) rows, count(*) unique_events,
           sum(copies) / count(*) rows_per_unique_event,
           sum(copies) FILTER (copies > 1 AND files > 1) / sum(copies) share_rows_dup_across_files,
           sum(copies) FILTER (copies > 1 AND files = 1) / sum(copies) share_rows_dup_within_file
    FROM dup JOIN cls USING (term) GROUP BY cls ORDER BY cls""",
           note="An event = (term, session_id, search_time, prefixes). Expect rows_per_unique_event to rise "
                "towards 2 for doubled terms as more files are included, if they are cross-file copies.")

rep.table("3b. Duplicate events across all terms in the downloaded files", """
    SELECT sum(copies) rows, count(*) unique_events, 1 - count(*) / sum(copies) duplicate_row_share,
           max(copies) max_copies FROM dup""")

con.execute(f"""CREATE TABLE esci_missing AS
    SELECT query, count(*) n_judgments FROM '{ESCI}'
    WHERE product_locale = 'us'
      AND regexp_replace(lower(trim(query)), '\\s+', ' ', 'g') NOT IN (SELECT term FROM '{POP}')
    GROUP BY query ORDER BY n_judgments DESC, query LIMIT 30""")

rep.table("4. Most-judged ESCI US queries missing from QAC train: present in QAC test?", f"""
    SELECT m.query, m.n_judgments, count(t.final_search_term) test_events
    FROM esci_missing m LEFT JOIN '{TEST}' t ON t.final_search_term = m.query
    GROUP BY ALL ORDER BY n_judgments DESC, m.query""",
           note="QAC test = 20k random searches from 2023-10-01..14. A head term absent from 395M train "
                "events but present in 20k test events was removed from train, not rare.")

rep.table("4b. QAC test-split terms absent from the train population, by test frequency", f"""
    WITH t AS (SELECT final_search_term term, count(*) n FROM '{TEST}' GROUP BY 1)
    SELECT CASE WHEN n = 1 THEN '1' WHEN n = 2 THEN '2' WHEN n < 5 THEN '3-4' ELSE '5+' END test_events,
           count(*) test_terms, count(*) FILTER (term NOT IN (SELECT term FROM '{POP}')) absent_from_train,
           count(*) FILTER (term NOT IN (SELECT term FROM '{POP}')) / count(*) absent_share
    FROM t GROUP BY 1 ORDER BY min(n)""",
           note="A term searched 2+ times in a 20k random sample of two weeks is a head term "
                "(roughly >= 10k searches/month); it should essentially never be missing from a month of train.")

rep.table("5. search_time range of downloaded train files", """
    SELECT min(search_time) first_search, max(search_time) last_search, count(DISTINCT search_time[:10]) n_days FROM sample""")

rep.write(pathlib.Path("docs/qac-anomalies.md"))
print("wrote docs/qac-anomalies.md")
