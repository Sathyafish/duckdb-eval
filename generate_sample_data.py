"""Generate a sample Excel workbook for the DuckDB evaluation POC.

Sheets: customers, products, orders (large fact table), readme.
The data includes deliberate quality issues (nulls, duplicate order IDs,
inconsistent casing) so the POC can also show data-cleaning queries.

Usage:
    python generate_sample_data.py                  # 200,000 orders
    python generate_sample_data.py --orders 1000000 # stress test (Excel max is 1,048,575 rows)
"""
import argparse
import os

import numpy as np
import pandas as pd

REGIONS = ["North America", "EMEA", "APAC", "LATAM"]
SEGMENTS = ["Enterprise", "Mid-market", "Small business", "Education"]
CATEGORIES = ["Design", "Engineering", "Construction", "Media", "Manufacturing"]
STATUSES = ["Completed", "Completed", "Completed", "Shipped", "Cancelled", "Returned"]


def build_customers(rng, n):
    return pd.DataFrame({
        "customer_id": np.arange(1, n + 1),
        "customer_name": ["Customer %05d" % i for i in range(1, n + 1)],
        "segment": rng.choice(SEGMENTS, n, p=[0.2, 0.3, 0.4, 0.1]),
        "region": rng.choice(REGIONS, n, p=[0.4, 0.3, 0.2, 0.1]),
        "signup_date": pd.to_datetime("2020-01-01")
        + pd.to_timedelta(rng.integers(0, 365 * 4, n), unit="D"),
    })


def build_products(rng, n):
    price = np.round(rng.uniform(10, 2000, n), 2)
    return pd.DataFrame({
        "product_id": np.arange(1, n + 1),
        "product_name": ["Product %03d" % i for i in range(1, n + 1)],
        "category": rng.choice(CATEGORIES, n),
        "unit_price": price,
        "unit_cost": np.round(price * rng.uniform(0.3, 0.8, n), 2),
    })


def build_orders(rng, n, n_customers, n_products, products):
    order_dates = pd.to_datetime("2022-01-01") + pd.to_timedelta(
        rng.integers(0, 365 * 3, n), unit="D")
    product_id = rng.integers(1, n_products + 1, n)
    df = pd.DataFrame({
        "order_id": np.arange(1, n + 1),
        "order_date": order_dates,
        "customer_id": rng.integers(1, n_customers + 1, n),
        "product_id": product_id,
        "quantity": rng.integers(1, 20, n),
        "discount_pct": rng.choice([0, 0, 0, 5, 10, 15, 20], n),
        "status": rng.choice(STATUSES, n),
        "channel": rng.choice(["Web", "Partner", "Direct sales"], n, p=[0.5, 0.3, 0.2]),
    })
    df["unit_price"] = products.set_index("product_id").loc[product_id, "unit_price"].values

    # Deliberate data quality issues for cleaning demos
    bad = rng.choice(n, size=max(1, n // 100), replace=False)
    df.loc[bad, "channel"] = None                                    # ~1% null channel
    low = rng.choice(n, size=max(1, n // 200), replace=False)
    df.loc[low, "status"] = df.loc[low, "status"].str.lower()        # inconsistent casing
    dup = df.sample(n=max(1, n // 200), random_state=1)              # ~0.5% duplicate rows
    return pd.concat([df, dup], ignore_index=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--orders", type=int, default=200_000)
    ap.add_argument("--customers", type=int, default=5_000)
    ap.add_argument("--products", type=int, default=200)
    ap.add_argument("--out", default="data/sample_sales.xlsx")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    if args.orders > 1_040_000:
        raise SystemExit("Excel supports at most 1,048,576 rows per sheet; lower --orders.")

    rng = np.random.default_rng(args.seed)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)

    customers = build_customers(rng, args.customers)
    products = build_products(rng, args.products)
    orders = build_orders(rng, args.orders, args.customers, args.products, products)

    readme = pd.DataFrame({"sheet": ["customers", "products", "orders"],
                           "rows": [len(customers), len(products), len(orders)],
                           "notes": ["Dimension table",
                                     "Dimension table",
                                     "Fact table with ~1% null channel, mixed-case status, ~0.5% duplicate rows"]})

    with pd.ExcelWriter(args.out, engine="openpyxl", datetime_format="yyyy-mm-dd") as xw:
        readme.to_excel(xw, "readme", index=False)
        customers.to_excel(xw, "customers", index=False)
        products.to_excel(xw, "products", index=False)
        orders.to_excel(xw, "orders", index=False)

    print("Wrote %s (%d orders, %d customers, %d products)"
          % (args.out, len(orders), len(customers), len(products)))


if __name__ == "__main__":
    main()
