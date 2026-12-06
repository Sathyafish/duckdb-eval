# DuckDB evaluation POC

A sample Excel workbook plus a benchmark script that shows where DuckDB helps compared with pandas and raw Excel.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```bash
python generate_sample_data.py          # creates data/sample_sales.xlsx (200k orders)
python duckdb_poc.py                    # runs the evaluation
```

Scale up to stress test: `python generate_sample_data.py --orders 1000000` (Excel's limit is 1,048,576 rows per sheet).

## Data model

| Sheet | Rows (default) | Purpose |
|---|---|---|
| customers | 5,000 | Dimension: segment, region, signup date |
| products | 200 | Dimension: category, price, cost |
| orders | ~201,000 | Fact table with deliberate quality issues |
| readme | 3 | Sheet inventory |

Built-in data issues for cleaning demos: about 1% null `channel`, mixed-case `status` values, and about 0.5% duplicate rows.

## What the POC measures

1. **Ingest:** Excel vs CSV vs Parquet read time and file size.
2. **Analytics, DuckDB vs pandas:** group-by, 3-way join, window functions, top-N.
3. **SQL features:** `PIVOT`, `QUALIFY`, `SELECT DISTINCT * REPLACE`, querying Parquet files and DataFrames in place.
4. **Summary table** with speedups.

## Sample results

Run on 201k sales rows. DuckDB was faster than pandas on every task, and about 5x faster at loading the Excel file.

![DuckDB vs pandas benchmark results](docs/benchmark-results.jpg)

## How to read the results

- DuckDB's advantage grows with row count and query complexity (joins, windows, multi-column group-bys). Re-run with 1M orders to see it widen.
- Excel is the slowest ingest format. Converting once to Parquet gives much faster repeated reads and a much smaller file.
- Results depend on your machine; compare relative numbers, not absolutes.
