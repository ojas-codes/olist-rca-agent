# Phase 1: Fast Bulk CSV Loader via PostgreSQL COPY
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv(PROJECT_ROOT / ".env")

try:
    import psycopg2
except ImportError:
    psycopg2 = None

RAW_DIR = PROJECT_ROOT / "data" / "raw"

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


def _get_writer_connection():
    if psycopg2 is None:
        raise ModuleNotFoundError("psycopg2 is not installed. Run: pip install -r requirements.txt")
    pw = os.getenv("PG_PASSWORD")
    if not pw or pw == "your_postgres_password_here":
        raise RuntimeError(
            "PG_PASSWORD is not configured. Copy .env.example to .env and set your real PostgreSQL password."
        )
    conn = psycopg2.connect(
        host=os.getenv("PG_HOST", "localhost"),
        port=os.getenv("PG_PORT", "5432"),
        dbname=os.getenv("PG_DB", "olist_rca"),
        user=os.getenv("PG_USER", "postgres"),
        password=pw,
    )
    conn.autocommit = False
    return conn


def load_all_csvs(conn=None):
    own_conn = conn is None
    if own_conn:
        conn = _get_writer_connection()

    try:
        missing = [RAW_DIR / fname for fname, _ in CSV_TABLE_MAP if not (RAW_DIR / fname).exists()]
        if missing:
            missing_names = ", ".join(p.name for p in missing)
            raise FileNotFoundError(
                f"Missing {len(missing)} Kaggle CSV file(s) in {RAW_DIR}: {missing_names}\n"
                "Place all 9 Olist CSV files inside data/raw/ first."
            )

        with conn.cursor() as cur:
            for filename, table_name in CSV_TABLE_MAP:
                csv_path = RAW_DIR / filename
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
