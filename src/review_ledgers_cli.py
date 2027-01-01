# Phase 3 HITL Governance: Interactive Human-in-the-Loop Ledger Approval Tool
import os
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv()


def get_conn():
    return psycopg2.connect(
        host=os.getenv("PG_HOST", "localhost"),
        port=os.getenv("PG_PORT", "5432"),
        dbname=os.getenv("PG_DB", "olist_rca"),
        user=os.getenv("PG_USER", "postgres"),
        password=os.getenv("PG_PASSWORD"),
    )


def main():
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT anomaly_id, order_date, kpi_name, severity, root_cause_category,
                       pipeline_health_status, confidence_score, primary_driver_entity,
                       executive_summary, confirmed_drivers_text
                FROM agent.vw_rca_ledger_pbi
                WHERE review_status = 'PENDING_REVIEW'
                ORDER BY order_date DESC;
                """
            )
            rows = cur.fetchall()

        if not rows:
            print("All AI Evidence Ledgers have already been reviewed!")
            return

        print(f"Found {len(rows)} PENDING_REVIEW ledgers.\n")
        status_map = {"a": "APPROVED", "r": "REJECTED", "e": "NEEDS_EDIT"}

        for row in rows:
            print("=" * 72)
            print(f"Anomaly #{row['anomaly_id']} | Date: {row['order_date']} | KPI: {row['kpi_name']} ({row['severity']})")
            print(f"Category: {row['root_cause_category']} | Pipeline: {row['pipeline_health_status']} | Confidence: {row['confidence_score']}")
            print(f"Primary Driver: {row['primary_driver_entity']}")
            print(f"\nSummary:\n{row['executive_summary']}")
            print(f"\nConfirmed Drivers:\n{row['confirmed_drivers_text']}")
            print("-" * 72)

            choice = input("Decision -> [a] Approve | [r] Reject | [e] Needs Edit | [s] Skip | [q] Quit: ").strip().lower()
            if choice == "q":
                break
            if choice not in status_map:
                continue

            notes = input("Optional reviewer note (press Enter to skip): ").strip()
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE agent.rca_evidence_ledger
                    SET review_status = %s, reviewer_notes = NULLIF(%s, '')
                    WHERE anomaly_id = %s;
                    """,
                    (status_map[choice], notes, row["anomaly_id"]),
                )
            conn.commit()
            print(f"Marked Anomaly #{row['anomaly_id']} as {status_map[choice]}.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
