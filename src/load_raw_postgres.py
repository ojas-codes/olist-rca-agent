# Phase 1: Fast Bulk CSV Loader via PostgreSQL COPY
import os
from pathlib import Path
import psycopg2
from dotenv import load_dotenv

load_dotenv()

RAW_DIR = Path("data/raw")

CSV_TABLE_MAP = [
    ("olist_customers_dataset.csv", "raw.customers"),
    ("olist_sellers_dataset.csv", "raw.sellers"),
    ("product_category_name_translation.csv", "raw.category_translation"),
    ("olist_products_dataset.csv", "raw.products"),
    ("olist_orders_dataset.csv", "raw.orders"),
    ("olist_order_items_dataset.csv", "raw.order_items"),
    ("olist_order_payments_dataset.csv", "raw.order_payments"),
    ("olist_order_reviews_dataset.csv", "raw.order_reviews"),
    ("olist_geolocation_dataset.csv", "raw.geolocation"),
]


def load_all_csvs(conn=None):
    own_conn = conn is None
    if own_conn:
        conn = psycopg2.connect(
            host=os.getenv("PG_HOST", "localhost"),
            port=os.getenv("PG_PORT", "5432"),
            dbname=os.getenv("PG_DB", "olist_rca"),
            user=os.getenv("PG_USER", "postgres"),
            password=os.getenv("PG_PASSWORD"),
        )
        conn.autocommit = False

    try:
        with conn.cursor() as cur:
            for filename, table_name in CSV_TABLE_MAP:
                csv_path = RAW_DIR / filename
                if not csv_path.exists():
                    raise FileNotFoundError(
                        f"Missing Kaggle CSV: {csv_path}\n"
                        "Place all 9 Olist CSV files inside data/raw/ first."
                    )

                cur.execute(f"TRUNCATE TABLE {table_name};")
                with open(csv_path, "r", encoding="utf-8-sig") as f:
                    cur.copy_expert(
                        f"COPY {table_name} FROM STDIN WITH (FORMAT CSV, HEADER TRUE, NULL '')",
                        f,
                    )
                cur.execute(f"SELECT COUNT(*) FROM {table_name};")
                count = cur.fetchone()[0]
                print(f"  Loaded {table_name:<28} -> {count:>10,} rows")

        conn.commit()
        print("All 9 raw Olist tables loaded successfully.")
    except Exception:
        conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()


if __name__ == "__main__":
    load_all_csvs()
