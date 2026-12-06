"""DuckDB evaluation POC: shows where DuckDB helps versus pandas and raw Excel.

Run generate_sample_data.py first, then:
    python duckdb_poc.py
    python duckdb_poc.py --xlsx data/sample_sales.xlsx

Sections:
  1. Ingest: Excel vs CSV vs Parquet read speed and file size
  2. Analytics: DuckDB vs pandas on aggregation, join, window functions
  3. SQL features: pivot, QUALIFY, data-cleaning, querying files in place
  4. Summary table
"""
import argparse
import os
import time

import duckdb
import pandas as pd

RESULTS = []


def timed(label, fn, repeat=3):
    """Run fn `repeat` times, record best time in seconds, return last result."""
    best, out = None, None
    for _ in range(repeat):
        t = time.perf_counter()
        out = fn()
        dt = time.perf_counter() - t
        best = dt if best is None else min(best, dt)
    print("  %-48s %8.3fs" % (label, best))
    return best, out


def size_mb(path):
    return os.path.getsize(path) / 1e6


def load_excel_into_duckdb(con, xlsx):
    """Prefer DuckDB's native read_xlsx; fall back to pandas if the extension is unavailable."""
    try:
        con.execute("INSTALL excel; LOAD excel;")
        for sheet in ("customers", "products", "orders"):
            con.execute("CREATE OR REPLACE TABLE %s AS SELECT * FROM read_xlsx('%s', sheet='%s')"
                        % (sheet, xlsx, sheet))
        return "duckdb read_xlsx"
    except Exception as exc:  # extension missing/offline
        print("  (excel extension unavailable: %s; using pandas)" % exc)
        for sheet in ("customers", "products", "orders"):
            df = pd.read_excel(xlsx, sheet_name=sheet)  # noqa: F841 - used via replacement scan
            con.execute("CREATE OR REPLACE TABLE %s AS SELECT * FROM df" % sheet)
        return "pandas read_excel"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx", default="data/sample_sales.xlsx")
    ap.add_argument("--workdir", default="data")
    args = ap.parse_args()

    con = duckdb.connect()
    print("DuckDB %s | pandas %s\n" % (duckdb.__version__, pd.__version__))

    # ------------------------------------------------------------------ 1. ingest
    print("1. Ingest")
    t0 = time.perf_counter()
    method = load_excel_into_duckdb(con, args.xlsx)
    xlsx_load = time.perf_counter() - t0
    print("  %-48s %8.3fs" % ("Load Excel into DuckDB (%s)" % method, xlsx_load))

    t0 = time.perf_counter()
    pdf = {s: pd.read_excel(args.xlsx, sheet_name=s) for s in ("customers", "products", "orders")}
    pandas_xlsx_load = time.perf_counter() - t0
    print("  %-48s %8.3fs" % ("Load Excel into pandas (read_excel)", pandas_xlsx_load))

    csv_path = os.path.join(args.workdir, "orders.csv")
    pq_path = os.path.join(args.workdir, "orders.parquet")
    con.execute("COPY orders TO '%s' (HEADER)" % csv_path)
    con.execute("COPY orders TO '%s' (FORMAT PARQUET)" % pq_path)
    t_csv, _ = timed("Read orders CSV via DuckDB",
                     lambda: con.execute("SELECT count(*) FROM read_csv_auto('%s')" % csv_path).fetchone())
    t_pq, _ = timed("Read orders Parquet via DuckDB",
                    lambda: con.execute("SELECT count(*) FROM read_parquet('%s')" % pq_path).fetchone())
    print("  Sizes: xlsx %.1f MB | csv %.1f MB | parquet %.1f MB\n"
          % (size_mb(args.xlsx), size_mb(csv_path), size_mb(pq_path)))
    RESULTS.append(("Load data", pandas_xlsx_load, xlsx_load))

    orders_pd, cust_pd, prod_pd = pdf["orders"], pdf["customers"], pdf["products"]
    orders_pd["revenue"] = orders_pd.quantity * orders_pd.unit_price * (1 - orders_pd.discount_pct / 100.0)
    con.execute("""CREATE OR REPLACE VIEW orders_enriched AS
                   SELECT *, quantity * unit_price * (1 - discount_pct / 100.0) AS revenue FROM orders""")

    # ------------------------------------------------------------------ 2. analytics
    print("2. Analytics: pandas vs DuckDB (best of 3)")

    q_agg = """SELECT strftime(order_date, '%Y-%m') AS month, count(*) AS orders, sum(revenue) AS revenue
               FROM orders_enriched GROUP BY 1 ORDER BY 1"""
    tp, _ = timed("Monthly revenue  | pandas", lambda: (
        orders_pd.assign(month=orders_pd.order_date.dt.strftime("%Y-%m"))
        .groupby("month").agg(orders=("order_id", "count"), revenue=("revenue", "sum")).reset_index()))
    td, _ = timed("Monthly revenue  | DuckDB", lambda: con.execute(q_agg).df())
    RESULTS.append(("Group-by aggregation", tp, td))

    q_join = """SELECT c.region, p.category, sum(o.revenue) AS revenue
                FROM orders_enriched o
                JOIN customers c USING (customer_id)
                JOIN products p USING (product_id)
                GROUP BY 1, 2 ORDER BY revenue DESC"""
    tp, _ = timed("3-way join+agg  | pandas", lambda: (
        orders_pd.merge(cust_pd, on="customer_id").merge(prod_pd, on="product_id")
        .groupby(["region", "category"], as_index=False).revenue.sum()
        .sort_values("revenue", ascending=False)))
    td, _ = timed("3-way join+agg  | DuckDB", lambda: con.execute(q_join).df())
    RESULTS.append(("Join + aggregation", tp, td))

    q_win = """SELECT customer_id, order_date, revenue,
                      sum(revenue) OVER (PARTITION BY customer_id ORDER BY order_date, order_id) AS running_revenue,
                      row_number() OVER (PARTITION BY customer_id ORDER BY revenue DESC) AS rank_in_customer
               FROM orders_enriched"""

    def pandas_window():
        d = orders_pd.sort_values(["customer_id", "order_date", "order_id"]).copy()
        d["running_revenue"] = d.groupby("customer_id").revenue.cumsum()
        d["rank_in_customer"] = d.groupby("customer_id").revenue.rank(method="first", ascending=False)
        return d

    tp, _ = timed("Window functions | pandas", pandas_window)
    td, _ = timed("Window functions | DuckDB", lambda: con.execute(q_win).df())
    RESULTS.append(("Window functions", tp, td))

    q_top = """SELECT * FROM (
                 SELECT customer_id, sum(revenue) AS revenue,
                        rank() OVER (ORDER BY sum(revenue) DESC) AS rnk
                 FROM orders_enriched WHERE status ILIKE 'completed' GROUP BY customer_id)
               WHERE rnk <= 10"""
    tp, _ = timed("Top-10 customers | pandas", lambda: (
        orders_pd[orders_pd.status.str.lower() == "completed"]
        .groupby("customer_id").revenue.sum().nlargest(10)))
    td, _ = timed("Top-10 customers | DuckDB", lambda: con.execute(q_top).df())
    RESULTS.append(("Filter + top-N", tp, td))
    print()

    # ------------------------------------------------------------------ 3. SQL features
    print("3. SQL features that are hard in Excel")

    print("  a) PIVOT: revenue by region (rows) x category (columns)")
    print(con.execute("""PIVOT (SELECT c.region, p.category, o.revenue
                                FROM orders_enriched o JOIN customers c USING (customer_id)
                                JOIN products p USING (product_id))
                         ON category USING round(sum(revenue)) GROUP BY region ORDER BY region""")
          .df().to_string(index=False))

    print("\n  b) QUALIFY: each customer's single largest order (no subquery)")
    print(con.execute("""SELECT customer_id, order_id, round(revenue, 2) AS revenue
                         FROM orders_enriched
                         QUALIFY row_number() OVER (PARTITION BY customer_id ORDER BY revenue DESC) = 1
                         ORDER BY revenue DESC LIMIT 5""").df().to_string(index=False))

    print("\n  c) Data quality profile of the orders sheet")
    print(con.execute("""SELECT count(*) AS total_rows,
                                count(*) - count(DISTINCT order_id) AS duplicate_order_ids,
                                count(*) FILTER (WHERE channel IS NULL) AS null_channel,
                                count(DISTINCT status) AS distinct_status_raw,
                                count(DISTINCT lower(status)) AS distinct_status_clean
                         FROM orders""").df().to_string(index=False))

    print("\n  d) Dedupe + normalise in one statement")
    print(con.execute("""SELECT count(*) AS clean_rows FROM (
                           SELECT DISTINCT * REPLACE (lower(status) AS status) FROM orders)""").fetchone())

    print("\n  e) Query Parquet in place, no load step (SQL straight on the file)")
    print(con.execute("""SELECT status, count(*) AS n, round(avg(quantity), 2) AS avg_qty
                         FROM '%s' GROUP BY 1 ORDER BY n DESC""" % pq_path).df().to_string(index=False))

    print("\n  f) Query a pandas DataFrame directly with SQL (zero copy)")
    print(con.execute("SELECT region, count(*) AS customers FROM cust_pd GROUP BY 1 ORDER BY 2 DESC")
          .df().to_string(index=False))

    # ------------------------------------------------------------------ 4. summary
    print("\n4. Summary (best of 3, seconds)")
    print("  %-24s %10s %10s %9s" % ("Task", "pandas", "DuckDB", "Speedup"))
    for name, p, d in RESULTS:
        print("  %-24s %10.3f %10.3f %8.1fx" % (name, p, d, p / d if d else float("inf")))
    print("\n  Load row compares pandas read_excel vs the DuckDB Excel load path used above.")
    print("  Parquet read %.3fs vs CSV %.3fs vs Excel %.3fs (DuckDB)." % (t_pq, t_csv, xlsx_load))


if __name__ == "__main__":
    main()
