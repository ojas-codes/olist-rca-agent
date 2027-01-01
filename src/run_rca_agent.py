# Phase 3: CLI Runner with Rate-Limit Handling & Ledger Persistence
import argparse
import json
import os
import time
from datetime import date
from decimal import Decimal
from pathlib import Path
import psycopg2
from psycopg2.extras import RealDictCursor, Json
from dotenv import load_dotenv

from src.agent.graph import build_rca_graph

load_dotenv()

LOGS_DIR = Path("logs")
LOGS_DIR.mkdir(exist_ok=True)


def get_writer_connection():
    return psycopg2.connect(
        host=os.getenv("PG_HOST", "localhost"),
        port=os.getenv("PG_PORT", "5432"),
        dbname=os.getenv("PG_DB", "olist_rca"),
        user=os.getenv("PG_USER", "postgres"),
        password=os.getenv("PG_PASSWORD"),
    )


def _normalize_row(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if isinstance(v, Decimal):
            out[k] = float(v)
        elif isinstance(v, date):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


def fetch_target_anomalies(conn, anomaly_id: int | None, top_n: int, include_favorable: bool) -> list[dict]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        if anomaly_id is not None:
            cur.execute("SELECT * FROM agent.anomaly_events WHERE anomaly_id = %s;", (anomaly_id,))
        else:
            impact_filter = "" if include_favorable else "AND business_impact = 'ADVERSE'"
            cur.execute(
                f"""
                SELECT *
                FROM agent.anomaly_events
                WHERE investigation_status = 'PENDING'
                  {impact_filter}
                ORDER BY ABS(z_score) DESC
                LIMIT %s;
                """,
                (top_n,),
            )
        return [_normalize_row(dict(r)) for r in cur.fetchall()]


def save_ledger(conn, anomaly: dict, ledger: dict, sql_audit_log: list[dict], steps_taken: int):
    model_used = os.getenv("LLM_MODEL", "gemini-2.5-flash")
    upsert_sql = """
        INSERT INTO agent.rca_evidence_ledger (
            anomaly_id, order_date, kpi_name, root_cause_category,
            pipeline_health_status, confidence_score, executive_summary,
            primary_driver_entity, confirmed_drivers, hypotheses,
            data_limitations, next_tests, executed_sql_queries,
            steps_taken, model_used, review_status
        )
        VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s, %s, %s, 'PENDING_REVIEW'
        )
        ON CONFLICT (anomaly_id) DO UPDATE SET
            root_cause_category    = EXCLUDED.root_cause_category,
            pipeline_health_status = EXCLUDED.pipeline_health_status,
            confidence_score       = EXCLUDED.confidence_score,
            executive_summary      = EXCLUDED.executive_summary,
            primary_driver_entity  = EXCLUDED.primary_driver_entity,
            confirmed_drivers      = EXCLUDED.confirmed_drivers,
            hypotheses             = EXCLUDED.hypotheses,
            data_limitations       = EXCLUDED.data_limitations,
            next_tests             = EXCLUDED.next_tests,
            executed_sql_queries   = EXCLUDED.executed_sql_queries,
            steps_taken            = EXCLUDED.steps_taken,
            model_used             = EXCLUDED.model_used,
            review_status          = 'PENDING_REVIEW',
            created_at             = NOW();
    """
    with conn.cursor() as cur:
        cur.execute(
            upsert_sql,
            (
                anomaly["anomaly_id"],
                anomaly["order_date"],
                anomaly["kpi_name"],
                ledger["root_cause_category"],
                ledger["pipeline_health_status"],
                ledger["confidence_score"],
                ledger["executive_summary"],
                ledger["primary_driver_entity"],
                Json(ledger["confirmed_drivers"]),
                Json(ledger["hypotheses"]),
                Json(ledger["data_limitations"]),
                Json(ledger["next_tests"]),
                Json(sql_audit_log),
                steps_taken,
                model_used,
            ),
        )
        cur.execute(
            "UPDATE agent.anomaly_events SET investigation_status = 'COMPLETED' WHERE anomaly_id = %s;",
            (anomaly["anomaly_id"],),
        )
    conn.commit()


def main():
    parser = argparse.ArgumentParser(description="Run Bounded LangGraph RCA Agent")
    parser.add_argument("--anomaly-id", type=int, default=None, help="Investigate one specific anomaly_id")
    parser.add_argument("--top-n", type=int, default=5, help="Number of top PENDING anomalies to investigate")
    parser.add_argument("--include-favorable", action="store_true", help="Include FAVORABLE spikes (e.g. Black Friday)")
    parser.add_argument("--sleep-sec", type=float, default=3.0, help="Delay between runs for free-tier API rate limits")
    args = parser.parse_args()

    conn = get_writer_connection()
    graph = build_rca_graph()

    try:
        targets = fetch_target_anomalies(conn, args.anomaly_id, args.top_n, args.include_favorable)
        if not targets:
            print("No matching PENDING anomalies found.")
            return

        for idx, anomaly in enumerate(targets, 1):
            aid = anomaly["anomaly_id"]
            print(f"\n[{idx}/{len(targets)}] Investigating anomaly_id={aid} | {anomaly['order_date']} | {anomaly['kpi_name']} (z={anomaly['z_score']})")

            final_state = graph.invoke(
                {"anomaly": anomaly, "messages": [], "sql_audit_log": [], "step_count": 0}
            )
            ledger = final_state["ledger"]
            audit = final_state["sql_audit_log"]
            steps = final_state["step_count"]

            save_ledger(conn, anomaly, ledger, audit, steps)

            trace_path = LOGS_DIR / f"rca_trace_{aid}_{anomaly['order_date']}.json"
            with open(trace_path, "w", encoding="utf-8") as f:
                json.dump({"anomaly": anomaly, "ledger": ledger, "sql_audit_log": audit}, f, indent=2, default=str)

            print(f"  Category   : {ledger['root_cause_category']} (Pipeline: {ledger['pipeline_health_status']})")
            print(f"  Driver     : {ledger['primary_driver_entity']} | Confidence: {ledger['confidence_score']}")
            print(f"  Steps/SQLs : {steps} tool steps | {len(audit)} logged SQL queries")
            print(f"  Summary    : {ledger['executive_summary']}")
            print(f"  Trace saved: {trace_path}")

            if idx < len(targets) and args.sleep_sec > 0:
                time.sleep(args.sleep_sec)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
