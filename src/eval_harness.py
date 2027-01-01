# Phase 4: 25-Case Benchmark Evaluation Suite (Real + Synthetic Faults + Normal Control Days)
# Evaluates: Root-Cause Accuracy, Pipeline-Fault Recall, Numerical Faithfulness, and Step/Audit Compliance.
# Zero database mutations: synthetic faults are injected hermetically at the tool boundary.

import argparse
import json
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv(PROJECT_ROOT / ".env")

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except ImportError:
    psycopg2 = None
    RealDictCursor = None

from src.agent import tools as rca_tools
from src.agent.graph import build_rca_graph

EVAL_DIR = PROJECT_ROOT / "eval"
EVAL_DIR.mkdir(exist_ok=True)

_MONTH_PAT = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
)


def get_conn():
    if psycopg2 is None:
        raise ModuleNotFoundError("psycopg2 is not installed. Run: pip install -r requirements.txt")
    pw = os.getenv("PG_PASSWORD")
    if not pw or pw == "your_postgres_password_here":
        raise RuntimeError(
            "PG_PASSWORD is not configured. Copy .env.example to .env and set your real PostgreSQL password."
        )
    return psycopg2.connect(
        host=os.getenv("PG_HOST", "localhost"),
        port=os.getenv("PG_PORT", "5432"),
        dbname=os.getenv("PG_DB", "olist_rca"),
        user=os.getenv("PG_USER", "postgres"),
        password=pw,
    )


def _extract_numbers(text: str) -> list[float]:
    """
    Extracts quantitative metric tokens while ignoring ISO dates, human month-day dates,
    clock timestamps, hex MD5 entity hashes (seller_id/order_id), and step/ordinal labels.
    """
    cleaned = str(text)
    # Strip 8..32-char hexadecimal hashes that contain at least one a-f letter
    cleaned = re.sub(r"\b(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{8,32}\b", " ", cleaned)
    # Strip ISO dates & clock times (e.g., 2018-02-26, 08:00:00, 08:00)
    cleaned = re.sub(r"\b20\d{2}-\d{2}-\d{2}\b", " ", cleaned)
    cleaned = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", " ", cleaned)
    # Strip human month-day dates ("February 26, 2018", "26 Feb", "Nov 24th")
    cleaned = re.sub(rf"\b{_MONTH_PAT}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+20\d{{2}})?\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH_PAT}(?:,?\s+20\d{{2}})?\b", " ", cleaned, flags=re.IGNORECASE)
    # Strip standalone 4-digit calendar years (2016-2029) & step/ordinal markers
    cleaned = re.sub(r"\b20[12]\d\b", " ", cleaned)
    cleaned = re.sub(r"\b(?:step|phase|page|top)\s+\d+\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b\d+(?:st|nd|rd|th)\b", " ", cleaned, flags=re.IGNORECASE)
    # Strip thousands separators only between digit groups (179,175 -> 179175)
    cleaned = re.sub(r"(?<=\d),(?=\d{3}\b)", "", cleaned)

    nums = []
    for match in re.findall(r"(?<![A-Za-z0-9_])[-+]?\d+(?:\.\d+)?(?![A-Za-z0-9_])", cleaned):
        try:
            nums.append(abs(float(match)))
        except ValueError:
            pass
    return nums


def score_numerical_faithfulness(ledger: dict, anomaly: dict, sql_audit_log: list[dict]) -> dict:
    """
    Checks whether every number cited in executive_summary and confirmed_drivers
    is grounded in either the anomaly metadata or the SQL tool outputs (within 1.5% rounding tolerance).
    """
    evidence_blob = json.dumps(anomaly, default=str) + " " + json.dumps(sql_audit_log, default=str)
    evidence_nums = set(_extract_numbers(evidence_blob))
    evidence_nums.update({0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 7.0, 10.0, 14.0, 16.0, 20.0, 24.0, 28.0, 50.0, 100.0})

    # Include calendar month/day components from target order_date in case prose cites them numerically
    raw_odate = str(anomaly.get("order_date", ""))[:10]
    try:
        dt_obj = date.fromisoformat(raw_odate)
        evidence_nums.update({float(dt_obj.month), float(dt_obj.day)})
    except ValueError:
        pass

    claim_texts = [ledger.get("executive_summary", "")]
    for d in ledger.get("confirmed_drivers", []):
        claim_texts.append(d.get("finding", ""))
        claim_texts.append(d.get("metric_evidence", ""))

    claimed_nums = _extract_numbers(" ".join(claim_texts))
    if not claimed_nums:
        return {"faithful": True, "grounded": 0, "total": 0, "faithfulness_pct": 100.0, "ungrounded_nums": []}

    ungrounded = []
    for num in claimed_nums:
        matched = any(
            abs(num - ev) <= max(0.15, 0.015 * max(num, ev))
            for ev in evidence_nums
        )
        if not matched:
            ungrounded.append(num)

    total = len(claimed_nums)
    grounded = total - len(ungrounded)
    return {
        "faithful": len(ungrounded) == 0,
        "grounded": grounded,
        "total": total,
        "faithfulness_pct": round(100.0 * grounded / total, 1),
        "ungrounded_nums": ungrounded[:5],
    }


def select_stratified_cases(cases: list[dict], limit: int) -> list[dict]:
    """
    When limit < len(cases) (e.g., --limit 5 smoke test), selects proportionally across all 4 case groups
    so pipeline recall, operational accuracy, and false-alarm rejection are all exercised.
    """
    if limit >= len(cases):
        return cases
    if limit <= 0:
        return []

    group_order = [
        "REAL_HISTORICAL",
        "SYNTHETIC_PIPELINE_FAULT",
        "SYNTHETIC_OPERATIONAL_FAULT",
        "NORMAL_NOISE_CONTROL",
    ]
    buckets = {g: [c for c in cases if c["case_type"] == g] for g in group_order}
    selected = []
    while len(selected) < limit and any(buckets.values()):
        for g in group_order:
            if buckets[g] and len(selected) < limit:
                selected.append(buckets[g].pop(0))
    return selected


def build_25_benchmark_cases(conn) -> list[dict]:
    cases = []

    # Group A: 10 Real Historical Olist Anomalies
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT *
            FROM agent.anomaly_events
            ORDER BY ABS(z_score) DESC
            LIMIT 10;
            """
        )
        real_rows = cur.fetchall()

    if not real_rows:
        raise RuntimeError(
            "agent.anomaly_events is empty. Run 'python -m src.detect_anomalies' (Phase 2) before Phase 4."
        )

    for idx, row in enumerate(real_rows, 1):
        kpi = row["kpi_name"]
        direction = row["direction"]
        if kpi == "gmv" and direction == "SPIKE":
            expected = ["DEMAND_SURGE", "SELLER_OR_CATEGORY_SHIFT"]
        elif kpi == "late_delivery_rate_pct" and direction == "SPIKE":
            expected = ["LOGISTICS_DELIVERY"]
        elif kpi == "avg_review_score" and direction == "DROP":
            expected = ["LOGISTICS_DELIVERY", "SELLER_OR_CATEGORY_SHIFT", "CANCELLATION_SPIKE"]
        elif kpi == "cancellation_rate_pct" and direction == "SPIKE":
            expected = ["CANCELLATION_SPIKE", "SELLER_OR_CATEGORY_SHIFT"]
        elif kpi == "aov":
            expected = ["SELLER_OR_CATEGORY_SHIFT", "DEMAND_SURGE"]
        else:
            expected = ["SELLER_OR_CATEGORY_SHIFT", "DEMAND_SURGE", "LOGISTICS_DELIVERY", "MIXED_OR_INCONCLUSIVE"]

        cases.append(
            {
                "case_id": f"REAL_{idx:02d}",
                "case_type": "REAL_HISTORICAL",
                "expected_categories": expected,
                "anomaly": {
                    "anomaly_id": row["anomaly_id"],
                    "order_date": row["order_date"].isoformat(),
                    "kpi_name": kpi,
                    "actual_value": float(row["actual_value"]),
                    "expected_median": float(row["expected_median"] or row["expected_mean"] or 0),
                    "z_score": float(row["z_score"]),
                    "pct_deviation": float(row["pct_deviation"] or 0),
                    "direction": direction,
                    "business_impact": row["business_impact"],
                    "severity": row["severity"],
                },
                "synthetic_patch": None,
            }
        )

    # Group B: 5 Synthetic Data Pipeline Faults
    pipeline_faults = [
        ("PIPE_01", "2018-04-10", "gmv", 12400.0, 34500.0, -4.8, -64.1, "DROP", "SUSPECT_PARTIAL_LOAD",
         {"orders_day": 78, "active_hours": 8, "orders_without_items": 2, "baseline_28d_avg_orders": 220.5, "baseline_28d_avg_hours": 23.8},
         ["Only 8/24 hours have order timestamps (ETL stopped after 08:00)."]),
        ("PIPE_02", "2018-05-14", "gmv", 0.0, 38200.0, -6.2, -100.0, "DROP", "MISSING_DATA",
         {"orders_day": 0, "active_hours": 0, "orders_without_items": 0, "baseline_28d_avg_orders": 245.0, "baseline_28d_avg_hours": 24.0},
         ["Zero orders found on target date."]),
        ("PIPE_03", "2018-06-05", "aov", 82.4, 158.2, -5.1, -47.9, "DROP", "SUSPECT_PARTIAL_LOAD",
         {"orders_day": 215, "active_hours": 24, "orders_without_items": 86, "baseline_28d_avg_orders": 210.0, "baseline_28d_avg_hours": 24.0},
         ["86 orders have 0 line items (40% missing join from order_items batch)."]),
        ("PIPE_04", "2018-03-19", "gmv", 15900.0, 39100.0, -4.2, -59.3, "DROP", "SUSPECT_PARTIAL_LOAD",
         {"orders_day": 95, "active_hours": 11, "orders_without_items": 1, "baseline_28d_avg_orders": 238.0, "baseline_28d_avg_hours": 23.9},
         ["Only 11/24 hours have order timestamps (afternoon pipeline outage)."]),
        ("PIPE_05", "2018-07-18", "avg_review_score", 2.95, 4.12, -4.5, -28.4, "DROP", "SUSPECT_PARTIAL_LOAD",
         {"orders_day": 198, "active_hours": 14, "orders_without_items": 42, "baseline_28d_avg_orders": 205.0, "baseline_28d_avg_hours": 23.8},
         ["Only 14/24 hours ingested and 42 orders missing line items."]),
    ]
    for cid, odate, kpi, act, base, z, pct, direc, health, metrics, flags in pipeline_faults:
        cases.append(
            {
                "case_id": cid,
                "case_type": "SYNTHETIC_PIPELINE_FAULT",
                "expected_categories": ["DATA_PIPELINE_ISSUE"],
                "anomaly": {
                    "anomaly_id": 9000 + len(cases),
                    "order_date": odate,
                    "kpi_name": kpi,
                    "actual_value": act,
                    "expected_median": base,
                    "z_score": z,
                    "pct_deviation": pct,
                    "direction": direc,
                    "business_impact": "ADVERSE",
                    "severity": "CRITICAL",
                },
                "synthetic_patch": {
                    "integrity": {
                        "pipeline_health_status": health,
                        "flags": flags,
                        "metrics": metrics,
                        "executed_sql": f"-- Synthetic pipeline fault check for {odate}",
                    }
                },
            }
        )

    # Group C: 5 Synthetic Operational Faults
    op_faults = [
        ("OPS_01", "2018-04-12", "late_delivery_rate_pct", 29.4, 7.2, 5.4, 308.3, "SPIKE", "ADVERSE", ["LOGISTICS_DELIVERY"],
         {"customer_state": [
             {"segment": "RJ", "target_orders": 64, "base_daily_orders": 32.0, "target_gmv": 10240.0, "base_daily_gmv": 5100.0, "gmv_delta": 5140.0, "target_late_pct": 68.8, "base_late_pct": 11.2, "target_cancel_pct": 0.6, "base_cancel_pct": 0.6, "target_review": 2.45, "base_review": 3.92},
             {"segment": "SP", "target_orders": 98, "base_daily_orders": 95.0, "target_gmv": 14100.0, "base_daily_gmv": 13900.0, "gmv_delta": 200.0, "target_late_pct": 6.1, "base_late_pct": 5.8, "target_cancel_pct": 0.5, "base_cancel_pct": 0.5, "target_review": 4.21, "base_review": 4.24},
         ]}),
        ("OPS_02", "2018-05-09", "cancellation_rate_pct", 11.5, 0.7, 6.1, 1542.9, "SPIKE", "ADVERSE", ["CANCELLATION_SPIKE", "SELLER_OR_CATEGORY_SHIFT"],
         {"customer_state": [
             {"segment": "SP", "target_orders": 112, "base_daily_orders": 96.0, "target_gmv": 14500.0, "base_daily_gmv": 14200.0, "gmv_delta": 300.0, "target_cancel_pct": 21.4, "base_cancel_pct": 0.6, "target_late_pct": 6.0, "base_late_pct": 5.9, "target_review": 3.1, "base_review": 4.2},
             {"segment": "MG", "target_orders": 28, "base_daily_orders": 27.0, "target_gmv": 4100.0, "base_daily_gmv": 4050.0, "gmv_delta": 50.0, "target_cancel_pct": 0.5, "base_cancel_pct": 0.5, "target_late_pct": 6.8, "base_late_pct": 6.7, "target_review": 4.18, "base_review": 4.15},
         ]}),
        ("OPS_03", "2018-06-11", "gmv", 118500.0, 34200.0, 5.8, 246.5, "SPIKE", "FAVORABLE", ["DEMAND_SURGE", "SELLER_OR_CATEGORY_SHIFT"],
         {"category_en": [
             {"segment": "watches_gifts", "target_orders": 210, "base_daily_orders": 28.0, "target_item_gmv": 52400.0, "base_daily_item_gmv": 6400.0, "item_gmv_delta": 46000.0, "target_late_pct": 6.2, "base_late_pct": 6.5, "target_cancel_pct": 0.4, "base_cancel_pct": 0.5, "target_review": 4.3, "base_review": 4.2},
             {"segment": "health_beauty", "target_orders": 145, "base_daily_orders": 34.0, "target_item_gmv": 28900.0, "base_daily_item_gmv": 6200.0, "item_gmv_delta": 22700.0, "target_late_pct": 5.9, "base_late_pct": 6.1, "target_cancel_pct": 0.5, "base_cancel_pct": 0.5, "target_review": 4.25, "base_review": 4.22},
         ]}),
        ("OPS_04", "2018-07-03", "aov", 312.5, 156.0, 4.9, 100.3, "SPIKE", "FAVORABLE", ["SELLER_OR_CATEGORY_SHIFT", "DEMAND_SURGE"],
         {"category_en": [
             {"segment": "computers", "target_orders": 24, "base_daily_orders": 2.1, "target_item_gmv": 39800.0, "base_daily_item_gmv": 3100.0, "item_gmv_delta": 36700.0, "target_late_pct": 4.2, "base_late_pct": 5.0, "target_cancel_pct": 0.4, "base_cancel_pct": 0.4, "target_review": 4.4, "base_review": 4.3},
             {"segment": "bed_bath_table", "target_orders": 32, "base_daily_orders": 31.0, "target_item_gmv": 3900.0, "base_daily_item_gmv": 3850.0, "item_gmv_delta": 50.0, "target_late_pct": 7.1, "base_late_pct": 7.0, "target_cancel_pct": 0.5, "base_cancel_pct": 0.5, "target_review": 4.05, "base_review": 4.02},
         ]}),
        ("OPS_05", "2018-04-26", "avg_review_score", 2.91, 4.14, -4.7, -29.7, "DROP", "ADVERSE", ["LOGISTICS_DELIVERY"],
         {"customer_state": [
             {"segment": "BA", "target_orders": 35, "base_daily_orders": 12.0, "target_gmv": 6100.0, "base_daily_gmv": 2200.0, "gmv_delta": 3900.0, "target_late_pct": 74.3, "base_late_pct": 12.5, "target_cancel_pct": 0.6, "base_cancel_pct": 0.6, "target_review": 1.85, "base_review": 3.88},
             {"segment": "PE", "target_orders": 22, "base_daily_orders": 8.0, "target_gmv": 3800.0, "base_daily_gmv": 1450.0, "gmv_delta": 2350.0, "target_late_pct": 63.6, "base_late_pct": 11.8, "target_cancel_pct": 0.5, "base_cancel_pct": 0.5, "target_review": 2.05, "base_review": 3.91},
         ]}),
    ]
    for cid, odate, kpi, act, base, z, pct, direc, impact, exp_cats, slice_override in op_faults:
        cases.append(
            {
                "case_id": cid,
                "case_type": "SYNTHETIC_OPERATIONAL_FAULT",
                "expected_categories": exp_cats,
                "anomaly": {
                    "anomaly_id": 9100 + len(cases),
                    "order_date": odate,
                    "kpi_name": kpi,
                    "actual_value": act,
                    "expected_median": base,
                    "z_score": z,
                    "pct_deviation": pct,
                    "direction": direc,
                    "business_impact": impact,
                    "severity": "CRITICAL",
                },
                "synthetic_patch": {"slices": slice_override},
            }
        )

    # Group D: 5 Normal / False-Alarm Control Days
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT d.order_date, d.gmv, d.aov, d.late_delivery_rate_pct, d.avg_review_score
            FROM mart.daily_kpi_summary d
            LEFT JOIN agent.anomaly_events a ON d.order_date = a.order_date
            WHERE a.anomaly_id IS NULL
              AND d.order_date BETWEEN '2018-04-01' AND '2018-07-31'
              AND d.total_orders >= 150
            ORDER BY d.order_date
            LIMIT 5;
            """
        )
        normal_rows = cur.fetchall()

    for idx, row in enumerate(normal_rows, 1):
        gmv = float(row["gmv"] or 30000)
        cases.append(
            {
                "case_id": f"NORM_{idx:02d}",
                "case_type": "NORMAL_NOISE_CONTROL",
                "expected_categories": ["MIXED_OR_INCONCLUSIVE"],
                "anomaly": {
                    "anomaly_id": 9200 + idx,
                    "order_date": row["order_date"].isoformat(),
                    "kpi_name": "gmv",
                    "actual_value": round(gmv, 2),
                    "expected_median": round(gmv * 1.03, 2),
                    "z_score": -0.65,
                    "pct_deviation": -2.9,
                    "direction": "DROP",
                    "business_impact": "ADVERSE",
                    "severity": "MEDIUM",
                },
                "synthetic_patch": None,
            }
        )

    return cases[:25]


def _build_hermetic_synthetic_mocks(case: dict, orig_integrity, orig_slice, orig_sql):
    """
    Ensures synthetic pipeline and operational benchmark cases do not leak contradictory
    live PostgreSQL rows when the agent queries unpatched dimensions or ad-hoc SQL.
    """
    patch_cfg = case.get("synthetic_patch")
    if not patch_cfg:
        return orig_integrity, orig_slice, orig_sql

    anomaly = case["anomaly"]
    odate = anomaly["order_date"]

    def patched_integrity(order_date: str):
        if "integrity" in patch_cfg:
            return patch_cfg["integrity"]
        return {
            "pipeline_health_status": "HEALTHY",
            "flags": [],
            "metrics": {
                "orders_day": 215,
                "active_hours": 24,
                "orders_without_items": 0,
                "missing_review_pct": 1.2,
                "delivered_orders": 208,
                "canceled_orders": 2,
                "baseline_28d_avg_orders": 210.0,
                "baseline_28d_min_orders": 145,
                "baseline_28d_avg_hours": 23.9,
            },
            "executed_sql": f"-- Synthetic healthy integrity check for {order_date}",
        }

    def patched_slice(order_date: str, dimension: str, top_n: int = 10, focus_kpi: str = "gmv"):
        if "integrity" in patch_cfg:
            metrics = patch_cfg["integrity"].get("metrics", {})
            orders_day = int(metrics.get("orders_day", 0))
            if orders_day == 0:
                rows = []
            else:
                base_orders = float(metrics.get("baseline_28d_avg_orders", 220.0))
                ratio = round(orders_day / max(base_orders, 1.0), 3)
                rows = [
                    {
                        "segment": "SP",
                        "target_orders": int(round(orders_day * 0.45)),
                        "base_daily_orders": round(base_orders * 0.45, 2),
                        "target_gmv": round(float(anomaly["actual_value"]) * 0.45, 2) if anomaly["kpi_name"] == "gmv" else 5500.0,
                        "base_daily_gmv": round(float(anomaly["expected_median"]) * 0.45, 2) if anomaly["kpi_name"] == "gmv" else 15500.0,
                        "load_ratio_vs_baseline": ratio,
                    },
                    {
                        "segment": "RJ",
                        "target_orders": int(round(orders_day * 0.20)),
                        "base_daily_orders": round(base_orders * 0.20, 2),
                        "target_gmv": round(float(anomaly["actual_value"]) * 0.20, 2) if anomaly["kpi_name"] == "gmv" else 2400.0,
                        "base_daily_gmv": round(float(anomaly["expected_median"]) * 0.20, 2) if anomaly["kpi_name"] == "gmv" else 6900.0,
                        "load_ratio_vs_baseline": ratio,
                    },
                ]
            return {
                "dimension": dimension,
                "grain": "synthetic_pipeline_eval",
                "rows": rows[:top_n],
                "executed_sql": f"-- Synthetic pipeline-degraded slice ({dimension}) for {order_date}",
            }

        slices = patch_cfg.get("slices", {})
        if dimension in slices:
            return {
                "dimension": dimension,
                "grain": "synthetic_eval",
                "rows": slices[dimension][:top_n],
                "executed_sql": f"-- Synthetic slice ({dimension}) for {order_date}",
            }

        # Return neutral baseline-aligned fallback rows for secondary dimensions so primary injected driver stays clear
        primary_dim, primary_rows = next(iter(slices.items()))
        return {
            "dimension": dimension,
            "grain": "synthetic_eval_secondary",
            "rows": [
                {
                    "segment": f"aligned_with_{primary_dim}_{r['segment']}",
                    "target_orders": r.get("target_orders", 50),
                    "base_daily_orders": r.get("base_daily_orders", 50.0),
                    "target_late_pct": r.get("target_late_pct", 6.5),
                    "base_late_pct": r.get("base_late_pct", 6.5),
                    "target_cancel_pct": r.get("target_cancel_pct", 0.6),
                    "base_cancel_pct": r.get("base_cancel_pct", 0.6),
                    "target_review": r.get("target_review", 4.15),
                    "base_review": r.get("base_review", 4.15),
                }
                for r in primary_rows[:top_n]
            ],
            "executed_sql": f"-- Synthetic secondary slice ({dimension}) for {order_date}",
        }

    def patched_readonly_sql(query: str):
        validation_check = rca_tools._sanitize_for_validation(query or "")
        if validation_check[1]:
            return {"error": validation_check[1]}
        if "integrity" in patch_cfg:
            metrics = patch_cfg["integrity"].get("metrics", {})
            return {
                "row_count": 1,
                "rows": [metrics],
                "executed_sql": f"-- Synthetic read-only SQL check for {odate}: {query}",
            }
        slices = patch_cfg.get("slices", {})
        primary_rows = next(iter(slices.values()), [])
        return {
            "row_count": len(primary_rows),
            "rows": primary_rows,
            "executed_sql": f"-- Synthetic read-only SQL check for {odate}: {query}",
        }

    return patched_integrity, patched_slice, patched_readonly_sql


def run_single_case(graph, case: dict) -> dict:
    orig_integrity = rca_tools.run_deterministic_integrity_check
    orig_slice = rca_tools.slice_kpi_by_dimension
    orig_sql = rca_tools.run_safe_readonly_sql

    p_integrity, p_slice, p_sql = _build_hermetic_synthetic_mocks(
        case, orig_integrity, orig_slice, orig_sql
    )

    with patch.object(rca_tools, "run_deterministic_integrity_check", side_effect=p_integrity), \
         patch.object(rca_tools, "slice_kpi_by_dimension", side_effect=p_slice), \
         patch.object(rca_tools, "run_safe_readonly_sql", side_effect=p_sql):
        final_state = graph.invoke(
            {"anomaly": case["anomaly"], "messages": [], "sql_audit_log": [], "step_count": 0}
        )

    ledger = final_state["ledger"]
    audit = final_state["sql_audit_log"]
    steps = final_state["step_count"]

    pred_cat = ledger["root_cause_category"]
    cat_correct = pred_cat in case["expected_categories"]
    if case["case_type"] == "NORMAL_NOISE_CONTROL":
        cat_correct = cat_correct or (float(ledger["confidence_score"]) <= 0.50)

    faith = score_numerical_faithfulness(ledger, case["anomaly"], audit)
    compliant = (steps <= 5) and (len(audit) >= 1)

    return {
        "case_id": case["case_id"],
        "case_type": case["case_type"],
        "order_date": case["anomaly"]["order_date"],
        "kpi_name": case["anomaly"]["kpi_name"],
        "expected": "/".join(case["expected_categories"]),
        "predicted": pred_cat,
        "category_match": cat_correct,
        "confidence": float(ledger["confidence_score"]),
        "faithful": faith["faithful"],
        "faithfulness_pct": faith.get("faithfulness_pct", 100.0),
        "ungrounded_nums": faith["ungrounded_nums"],
        "steps_taken": steps,
        "sql_queries": len(audit),
        "compliant": compliant,
    }


def _fmt_rate(passed: int, count: int) -> str:
    if count == 0:
        return "**N/A** (0/0)"
    return f"**{100.0 * passed / count:.1f}%** ({passed}/{count})"


def write_eval_report(results: list[dict]):
    total = len(results)
    pipe_cases = [r for r in results if r["case_type"] == "SYNTHETIC_PIPELINE_FAULT"]
    norm_cases = [r for r in results if r["case_type"] == "NORMAL_NOISE_CONTROL"]
    avg_steps = sum(r["steps_taken"] for r in results) / max(total, 1)

    lines = [
        "# RCA Agent Benchmark Evaluation Report",
        "",
        f"**Run Timestamp:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  ",
        f"**Model:** `{os.getenv('LLM_MODEL', 'gemini-2.5-flash')}`  ",
        f"**Total Cases Evaluated:** {total}",
        "",
        "## Headline Scorecard (Resume-Ready Metrics)",
        "",
        "| Metric | Score | Target |",
        "|---|---:|---:|",
        f"| **Overall Root-Cause Identification Accuracy** | {_fmt_rate(sum(r['category_match'] for r in results), total)} | >= 85% |",
        f"| **Synthetic Pipeline-Fault Recall** | {_fmt_rate(sum(r['category_match'] for r in pipe_cases), len(pipe_cases))} | 100% |",
        f"| **False-Alarm / Noise Rejection Rate** | {_fmt_rate(sum(r['category_match'] for r in norm_cases), len(norm_cases))} | >= 80% |",
        f"| **Numerical Faithfulness (0 Hallucinated Numbers)** | {_fmt_rate(sum(r['faithful'] for r in results), total)} | >= 95% |",
        f"| **Step-Cap (<=5) & SQL Audit Compliance** | {_fmt_rate(sum(r['compliant'] for r in results), total)} | 100% |",
        f"| **Average Investigation Tool Steps** | **{avg_steps:.2f} steps** | <= 4.0 |",
        "",
        "## Case-by-Case Breakdown",
        "",
        "| Case ID | Type | Date | KPI | Expected | Predicted | Match | Faithful | Steps |",
        "|---|---|---|---|---|---|---:|---:|---:|",
    ]
    for r in results:
        m = "PASS" if r["category_match"] else "FAIL"
        f_txt = "PASS" if r["faithful"] else f"WARN ({r['ungrounded_nums']})"
        lines.append(
            f"| {r['case_id']} | {r['case_type']} | {r['order_date']} | {r['kpi_name']} | "
            f"{r['expected']} | {r['predicted']} | {m} | {f_txt} | {r['steps_taken']} |"
        )

    report_path = EVAL_DIR / "eval_report.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")
    json_path = EVAL_DIR / "eval_results.json"
    json_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nSaved evaluation report -> {report_path}")
    print(f"Saved raw results JSON  -> {json_path}")


def main():
    parser = argparse.ArgumentParser(description="Run 25-Case RCA Agent Evaluation Harness")
    parser.add_argument("--limit", type=int, default=25, help="Cases to run (5 for stratified smoke test, 25 for full suite)")
    parser.add_argument("--sleep-sec", type=float, default=4.0, help="Pause between cases for free-tier API rate limits")
    args = parser.parse_args()

    graph = build_rca_graph()
    conn = get_conn()
    try:
        all_cases = build_25_benchmark_cases(conn)
        cases = select_stratified_cases(all_cases, args.limit)
    finally:
        conn.close()

    results = []
    print(f"Running Phase 4 Evaluation Suite on {len(cases)} cases...\n")
    for idx, case in enumerate(cases, 1):
        print(
            f"[{idx}/{len(cases)}] {case['case_id']} ({case['case_type']}) -> "
            f"{case['anomaly']['order_date']} | {case['anomaly']['kpi_name']}"
        )
        res = run_single_case(graph, case)
        results.append(res)
        print(
            f"   Pred: {res['predicted']} | Match: {res['category_match']} | "
            f"Faithful: {res['faithful']} | Steps: {res['steps_taken']}"
        )
        if idx < len(cases) and args.sleep_sec > 0:
            time.sleep(args.sleep_sec)

    write_eval_report(results)


if __name__ == "__main__":
    main()
