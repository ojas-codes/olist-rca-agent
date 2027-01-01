# One-Command Beginner Setup Script: Creates DB, Schemas, Raw Tables, Loads CSVs, Builds Star Schema & Agent Tables
import os
from pathlib import Path
import psycopg2
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT
from dotenv import load_dotenv

from src.load_raw_postgres import load_all_csvs

load_dotenv()

SQL_DIR = Path("sql")


def ensure_database_exists():
    db_name = os.getenv("PG_DB", "olist_rca")
    conn = psycopg2.connect(
        host=os.getenv("PG_HOST", "localhost"),
        port=os.getenv("PG_PORT", "5432"),
        dbname="postgres",
        user=os.getenv("PG_USER", "postgres"),
        password=os.getenv("PG_PASSWORD"),
    )
    conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s;", (db_name,))
            if not cur.fetchone():
                cur.execute(f'CREATE DATABASE "{db_name}";')
                print(f"[1/5] Created PostgreSQL database '{db_name}'.")
            else:
                print(f"[1/5] Database '{db_name}' already exists.")
    finally:
        conn.close()


def run_sql_file(conn, filename: str):
    path = SQL_DIR / filename
    sql_text = path.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(sql_text)
    conn.commit()
    print(f"  Executed {filename}")


def main():
    ensure_database_exists()

    conn = psycopg2.connect(
        host=os.getenv("PG_HOST", "localhost"),
        port=os.getenv("PG_PORT", "5432"),
        dbname=os.getenv("PG_DB", "olist_rca"),
        user=os.getenv("PG_USER", "postgres"),
        password=os.getenv("PG_PASSWORD"),
    )
    try:
        print("[2/5] Creating schemas, read-only AI role, and raw tables...")
        run_sql_file(conn, "00_init_schemas_roles.sql")
        ro_pw = os.getenv("PG_RO_PASSWORD", "change_me_local_dev")
        with conn.cursor() as cur:
            cur.execute("ALTER ROLE rca_agent_ro WITH PASSWORD %s;", (ro_pw,))
        conn.commit()
        run_sql_file(conn, "01_create_raw_tables.sql")

        print("[3/5] Bulk loading 9 Kaggle Olist CSVs into raw schema...")
        load_all_csvs(conn)

        print("[4/5] Building Star Schema marts & agent tables...")
        run_sql_file(conn, "02_build_mart_schema.sql")
        run_sql_file(conn, "04_create_anomaly_table.sql")
        run_sql_file(conn, "06_create_ledger_table.sql")

        print("[5/5] Running Phase 1 verification summary...")
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*) AS total_orders,
                    COUNT(*) FILTER (WHERE order_status = 'delivered') AS delivered_orders,
                    ROUND(100.0 * SUM(is_late_delivery) / NULLIF(COUNT(*) FILTER (WHERE order_status = 'delivered'), 0), 2) AS late_pct
                FROM mart.fact_orders;
                """
            )
            total, delivered, late_pct = cur.fetchone()
            print(f"  Verified mart.fact_orders -> {total:,} total | {delivered:,} delivered | {late_pct}% late delivery")
        print("\nSUCCESS! Phase 1 database & Star Schema are ready.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
