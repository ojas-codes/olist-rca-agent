import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.agent import tools as rca_tools
from src.agent.graph import (
    ConfirmedDriver,
    EvidenceLedger,
    HypothesisItem,
    enforce_deterministic_ledger_rules,
)
from src.detect_anomalies import KPI_CONFIG, detect_kpi_anomalies
from src.eval_harness import (
    _build_hermetic_synthetic_mocks,
    _extract_numbers,
    score_numerical_faithfulness,
    select_stratified_cases,
)
from src.export_excel_tracker import get_demo_data


class TestAnomalyDetector(unittest.TestCase):
    def test_weekend_split_detects_black_friday_and_resists_outlier_bleed(self):
        start = date(2017, 10, 1)
        rows = []
        for i in range(75):
            d = start + timedelta(days=i)
            is_wknd = d.weekday() >= 5
            base_gmv = 22000.0 if is_wknd else 34000.0
            # Small deterministic wave so MAD > 0
            noise = ((i % 7) - 3) * 450.0
            gmv = 179175.0 if d == date(2017, 11, 24) else base_gmv + noise
            rows.append(
                {
                    "order_date": d,
                    "is_weekend": is_wknd,
                    "total_orders": 220,
                    "gmv": gmv,
                }
            )
        df = pd.DataFrame(rows)
        found = detect_kpi_anomalies(df, "gmv", KPI_CONFIG["gmv"])
        flagged_dates = [r[0] for r in found]
        self.assertIn(date(2017, 11, 24), flagged_dates)
        # Normal post-Black-Friday days must NOT be falsely flagged as drops
        self.assertEqual(len(flagged_dates), 1)
        rec = found[0]
        self.assertEqual(rec[10], "SPIKE")
        self.assertEqual(rec[11], "FAVORABLE")
        self.assertEqual(rec[13], "CRITICAL")

    def test_tied_median_zero_mad_falls_back_safely_without_overflow(self):
        start = date(2018, 3, 1)
        rows = []
        for i in range(35):
            d = start + timedelta(days=i)
            # >50% identical values (0.30) to force MAD == 0 (or float residual ~1e-16),
            # with a few 0.55 days so rolling std > 0
            if i == 34:
                cancel_pct = 5.40
            elif i % 5 == 0:
                cancel_pct = 0.55
            else:
                cancel_pct = 0.30
            rows.append(
                {
                    "order_date": d,
                    "is_weekend": d.weekday() >= 5,
                    "total_orders": 200,
                    "cancellation_rate_pct": cancel_pct,
                }
            )
        df = pd.DataFrame(rows)
        found = detect_kpi_anomalies(df, "cancellation_rate_pct", KPI_CONFIG["cancellation_rate_pct"])
        self.assertEqual(len(found), 1)
        rec = found[0]
        self.assertEqual(rec[0], start + timedelta(days=34))
        self.assertLessEqual(abs(rec[8]), 999.0)  # z_score safely bounded
        self.assertEqual(rec[11], "ADVERSE")


class TestReadOnlySqlGuardrailsAndSlices(unittest.TestCase):
    def test_readonly_sql_allows_comments_and_english_words_without_syntax_break(self):
        captured = {}

        def fake_exec(sql, params=None, max_rows=50):
            captured["sql"] = sql
            return [{"order_date": "2018-02-26", "gmv": 47620.9}]

        query = """
        -- Check what orders do on this day; don't include canceled
        SELECT order_date, gmv
        FROM mart.daily_kpi_summary
        WHERE order_date = '2018-02-26' -- trailing comment must not eat closing paren
        """
        with patch.object(rca_tools, "execute_ro_query", side_effect=fake_exec):
            res = rca_tools.run_safe_readonly_sql(query)

        self.assertNotIn("error", res)
        self.assertEqual(res["row_count"], 1)
        self.assertIn("\n) AS _agent_subq LIMIT 50;", captured["sql"])

    def test_readonly_sql_blocks_injections_writes_and_raw_schema(self):
        blocked_queries = [
            "DELETE FROM mart.fact_orders",
            "SELECT '--' AS x; DROP TABLE mart.fact_orders",
            "WITH x AS (SELECT 1) INSERT INTO agent.anomaly_events VALUES (1)",
            "SELECT * FROM raw.orders LIMIT 5",
            "SELECT pg_sleep(10)",
            "SELECT $$hello$$",
        ]
        for q in blocked_queries:
            res = rca_tools.run_safe_readonly_sql(q)
            self.assertIn("error", res, f"Expected query to be blocked: {q}")

    def test_item_grain_slice_eliminates_fanout_excludes_canceled_and_sorts_by_focus_kpi(self):
        captured = {}

        def fake_exec(sql, params=None, max_rows=50):
            captured["sql"] = sql
            captured["params"] = params
            return []

        with patch.object(rca_tools, "execute_ro_query", side_effect=fake_exec):
            res = rca_tools.slice_kpi_by_dimension(
                order_date="2018-04-17",
                dimension="category_en",
                top_n=10,
                focus_kpi="cancellation_rate_pct",
            )

        self.assertEqual(res["grain"], "line_item_grain")
        sql_text = captured["sql"]
        # Pre-aggregated seg_orders CTE prevents multi-item order fan-out
        self.assertIn("WITH seg_orders AS", sql_text)
        self.assertIn("FILTER (WHERE is_canceled = 0)", sql_text)
        self.assertIn("target_cancel_pct", sql_text)
        self.assertIn("ABS(COALESCE(t.target_cancel_pct, 0) - COALESCE(b.base_cancel_pct, 0))", sql_text)


class TestEvidenceLedgerAndEvalHarness(unittest.TestCase):
    def test_evidence_ledger_clamps_bounds_and_enforces_pipeline_fault(self):
        ledger = EvidenceLedger(
            root_cause_category="DEMAND_SURGE",
            pipeline_health_status="HEALTHY",
            confidence_score=1.35,
            executive_summary="Drop on 2018-05-14.",
            primary_driver_entity="ETL Outage",
            confirmed_drivers=[
                ConfirmedDriver(finding=f"f{i}", metric_evidence="0 vs 245", supporting_slice="all")
                for i in range(7)
            ],
            hypotheses=[],
            data_limitations=[],
            next_tests=[],
        )
        dumped = ledger.model_dump()
        self.assertEqual(dumped["confidence_score"], 1.0)
        self.assertEqual(len(dumped["confirmed_drivers"]), 5)
        self.assertGreaterEqual(len(dumped["hypotheses"]), 1)

        enforced = enforce_deterministic_ledger_rules(
            dumped, {"pipeline_health_status": "MISSING_DATA"}
        )
        self.assertEqual(enforced["pipeline_health_status"], "MISSING_DATA")
        self.assertEqual(enforced["root_cause_category"], "DATA_PIPELINE_ISSUE")

    def test_faithfulness_ignores_human_dates_and_hex_hashes_but_catches_hallucinations(self):
        anomaly = {
            "order_date": "2018-02-26",
            "kpi_name": "late_delivery_rate_pct",
            "actual_value": 24.8,
            "expected_median": 7.9,
        }
        audit = [
            {
                "step": 1,
                "rows": [
                    {
                        "segment": "858105548d06a2c11223344556677889",
                        "target_late_pct": 54.2,
                        "base_late_pct": 12.1,
                    }
                ],
            }
        ]
        good_ledger = {
            "executive_summary": (
                "On February 26, 2018, late delivery rate spiked to 24.8% vs 7.9% baseline, "
                "led by seller 858105548d06a2c11223344556677889 at 54.2% vs 12.1%."
            ),
            "confirmed_drivers": [
                {
                    "finding": "Top 1 seller reached 54.2% late rate on 26 Feb.",
                    "metric_evidence": "54.2% target vs 12.1% 28d baseline",
                }
            ],
        }
        res_good = score_numerical_faithfulness(good_ledger, anomaly, audit)
        self.assertTrue(res_good["faithful"], f"Unexpected ungrounded numbers: {res_good['ungrounded_nums']}")

        bad_ledger = {
            "executive_summary": "Late delivery rate spiked to 83.7% across 419 orders.",
            "confirmed_drivers": [],
        }
        res_bad = score_numerical_faithfulness(bad_ledger, anomaly, audit)
        self.assertFalse(res_bad["faithful"])
        self.assertIn(83.7, res_bad["ungrounded_nums"])

    def test_stratified_cases_and_hermetic_synthetic_mocks(self):
        cases = (
            [{"case_id": f"R{i}", "case_type": "REAL_HISTORICAL"} for i in range(10)]
            + [{"case_id": f"P{i}", "case_type": "SYNTHETIC_PIPELINE_FAULT"} for i in range(5)]
            + [{"case_id": f"O{i}", "case_type": "SYNTHETIC_OPERATIONAL_FAULT"} for i in range(5)]
            + [{"case_id": f"N{i}", "case_type": "NORMAL_NOISE_CONTROL"} for i in range(5)]
        )
        sample_5 = select_stratified_cases(cases, 5)
        self.assertEqual(len(sample_5), 5)
        types = {c["case_type"] for c in sample_5}
        self.assertEqual(
            types,
            {
                "REAL_HISTORICAL",
                "SYNTHETIC_PIPELINE_FAULT",
                "SYNTHETIC_OPERATIONAL_FAULT",
                "NORMAL_NOISE_CONTROL",
            },
        )

        pipe_case = {
            "case_id": "PIPE_02",
            "case_type": "SYNTHETIC_PIPELINE_FAULT",
            "anomaly": {"order_date": "2018-05-14", "kpi_name": "gmv", "actual_value": 0.0, "expected_median": 38200.0},
            "synthetic_patch": {
                "integrity": {
                    "pipeline_health_status": "MISSING_DATA",
                    "flags": ["Zero orders found on target date."],
                    "metrics": {"orders_day": 0, "active_hours": 0},
                    "executed_sql": "-- synthetic",
                }
            },
        }
        def fail_if_called(*args, **kwargs):
            raise AssertionError("Live DB tool must not be called on synthetic fault!")

        p_int, p_slice, p_sql = _build_hermetic_synthetic_mocks(
            pipe_case, fail_if_called, fail_if_called, fail_if_called
        )
        self.assertEqual(p_int("2018-05-14")["pipeline_health_status"], "MISSING_DATA")
        self.assertEqual(p_slice("2018-05-14", "customer_state")["rows"], [])
        self.assertEqual(p_sql("SELECT COUNT(*) FROM mart.fact_orders")["rows"][0]["orders_day"], 0)

    def test_demo_data_and_sql_assets_integrity(self):
        ledgers, daily_kpis, sql_logs = get_demo_data()
        self.assertEqual(len(ledgers), 5)
        self.assertEqual(len(daily_kpis), 10)
        logged_ids = {entry["anomaly_id"] for entry in sql_logs}
        self.assertEqual(logged_ids, {101, 102, 103, 104, 105})

        project_root = Path(__file__).resolve().parent.parent
        dax_text = (project_root / "powerbi" / "dax_measures.dax").read_text(encoding="utf-8")
        self.assertIn("CONCATENATEX", dax_text)
        self.assertIn("HASONEVALUE('agent vw_rca_ledger_pbi'[anomaly_id])", dax_text)


if __name__ == "__main__":
    unittest.main()
