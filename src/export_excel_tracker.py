# Phase 5A: Automated Executive Excel Workbook Generator (Live Formulas, Conditional Formatting, Dropdowns & Charts)
import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from dotenv import load_dotenv
    load_dotenv(PROJECT_ROOT / ".env")
except ImportError:
    pass

try:
    import openpyxl
    from openpyxl.chart import BarChart, LineChart, Reference
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
except ImportError:
    openpyxl = None

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except ImportError:
    psycopg2 = None
    RealDictCursor = None

EXPORTS_DIR = PROJECT_ROOT / "exports"
EXPORTS_DIR.mkdir(exist_ok=True)

NAVY = "1F3864"
SLATE = "2F5597"
SUB_BG = "D9E1F2"
ZEBRA = "F7F9FC"
INPUT_BG = "EDF4FF"
WHITE = "FFFFFF"
BORDER_HEX = "D0D7DE"


def _thin_border():
    return Border(
        left=Side(style="thin", color=BORDER_HEX),
        right=Side(style="thin", color=BORDER_HEX),
        top=Side(style="thin", color=BORDER_HEX),
        bottom=Side(style="thin", color=BORDER_HEX),
    )


def get_demo_data():
    ledgers = [
        {
            "anomaly_id": 101, "order_date": "2017-11-24", "kpi_name": "gmv",
            "actual_value": 179175.40, "expected_median": 29450.20, "z_score": 14.82,
            "severity": "CRITICAL", "business_impact": "FAVORABLE",
            "root_cause_category": "DEMAND_SURGE", "pipeline_health_status": "HEALTHY",
            "confidence_score": 0.96, "primary_driver_entity": "Broad Surge (SP, RJ, watches_gifts)",
            "executive_summary": "GMV surged to R$ 179,175 vs R$ 29,450 28d median (+508%) across all major states led by SP and watches_gifts.",
            "review_status": "APPROVED", "reviewer_notes": "Verified Black Friday peak; monitor fulfillment SLA.",
            "steps_taken": 3, "sql_query_count": 4,
        },
        {
            "anomaly_id": 102, "order_date": "2018-02-26", "kpi_name": "late_delivery_rate_pct",
            "actual_value": 24.80, "expected_median": 7.90, "z_score": 4.95,
            "severity": "CRITICAL", "business_impact": "ADVERSE",
            "root_cause_category": "LOGISTICS_DELIVERY", "pipeline_health_status": "HEALTHY",
            "confidence_score": 0.92, "primary_driver_entity": "State: RJ (54.2% Late)",
            "executive_summary": "Late delivery rate spiked to 24.8% vs 7.9% baseline, heavily concentrated in Rio de Janeiro (54.2% late vs 12.1% baseline).",
            "review_status": "PENDING_REVIEW", "reviewer_notes": "",
            "steps_taken": 3, "sql_query_count": 4,
        },
        {
            "anomaly_id": 103, "order_date": "2018-03-05", "kpi_name": "avg_review_score",
            "actual_value": 3.42, "expected_median": 4.12, "z_score": -4.18,
            "severity": "HIGH", "business_impact": "ADVERSE",
            "root_cause_category": "LOGISTICS_DELIVERY", "pipeline_health_status": "HEALTHY",
            "confidence_score": 0.89, "primary_driver_entity": "Region: Southeast (RJ/ES Delays)",
            "executive_summary": "Average review score dropped to 3.42 vs 4.12 baseline, directly tracking a 22.4% late delivery rate in RJ and ES.",
            "review_status": "PENDING_REVIEW", "reviewer_notes": "",
            "steps_taken": 4, "sql_query_count": 5,
        },
        {
            "anomaly_id": 104, "order_date": "2018-04-17", "kpi_name": "cancellation_rate_pct",
            "actual_value": 4.85, "expected_median": 0.65, "z_score": 3.88,
            "severity": "HIGH", "business_impact": "ADVERSE",
            "root_cause_category": "CANCELLATION_SPIKE", "pipeline_health_status": "HEALTHY",
            "confidence_score": 0.84, "primary_driver_entity": "Category: health_beauty (SP)",
            "executive_summary": "Cancellation rate rose to 4.85% vs 0.65% baseline, concentrated in two SP sellers in health_beauty.",
            "review_status": "APPROVED", "reviewer_notes": "Escalated to seller operations.",
            "steps_taken": 3, "sql_query_count": 4,
        },
        {
            "anomaly_id": 105, "order_date": "2018-05-11", "kpi_name": "aov",
            "actual_value": 248.60, "expected_median": 155.40, "z_score": 3.41,
            "severity": "MEDIUM", "business_impact": "FAVORABLE",
            "root_cause_category": "SELLER_OR_CATEGORY_SHIFT", "pipeline_health_status": "HEALTHY",
            "confidence_score": 0.87, "primary_driver_entity": "Category: computers & watches_gifts",
            "executive_summary": "AOV jumped to R$ 248.60 vs R$ 155.40 baseline driven by high-ticket multi-item orders in computers and watches_gifts.",
            "review_status": "PENDING_REVIEW", "reviewer_notes": "",
            "steps_taken": 2, "sql_query_count": 3,
        },
    ]

    daily_kpis = [
        {"order_date": "2018-02-20", "total_orders": 265, "gmv": 41200.50, "aov": 155.47, "late_delivery_rate_pct": 8.2, "cancellation_rate_pct": 0.75, "avg_review_score": 4.10},
        {"order_date": "2018-02-21", "total_orders": 274, "gmv": 42980.10, "aov": 156.86, "late_delivery_rate_pct": 9.1, "cancellation_rate_pct": 0.73, "avg_review_score": 4.08},
        {"order_date": "2018-02-22", "total_orders": 288, "gmv": 44810.00, "aov": 155.59, "late_delivery_rate_pct": 11.4, "cancellation_rate_pct": 0.69, "avg_review_score": 3.98},
        {"order_date": "2018-02-23", "total_orders": 259, "gmv": 39920.40, "aov": 154.13, "late_delivery_rate_pct": 14.2, "cancellation_rate_pct": 0.77, "avg_review_score": 3.85},
        {"order_date": "2018-02-24", "total_orders": 195, "gmv": 29840.20, "aov": 153.03, "late_delivery_rate_pct": 17.9, "cancellation_rate_pct": 1.02, "avg_review_score": 3.74},
        {"order_date": "2018-02-25", "total_orders": 208, "gmv": 31950.80, "aov": 153.61, "late_delivery_rate_pct": 21.1, "cancellation_rate_pct": 0.96, "avg_review_score": 3.61},
        {"order_date": "2018-02-26", "total_orders": 302, "gmv": 47620.90, "aov": 157.69, "late_delivery_rate_pct": 24.8, "cancellation_rate_pct": 0.99, "avg_review_score": 3.49},
        {"order_date": "2018-02-27", "total_orders": 289, "gmv": 45100.30, "aov": 156.06, "late_delivery_rate_pct": 22.5, "cancellation_rate_pct": 0.69, "avg_review_score": 3.55},
        {"order_date": "2018-02-28", "total_orders": 276, "gmv": 43890.00, "aov": 159.02, "late_delivery_rate_pct": 19.4, "cancellation_rate_pct": 0.72, "avg_review_score": 3.66},
        {"order_date": "2018-03-01", "total_orders": 295, "gmv": 46210.50, "aov": 156.65, "late_delivery_rate_pct": 18.8, "cancellation_rate_pct": 0.68, "avg_review_score": 3.62},
    ]

    sql_logs = [
        {"anomaly_id": 101, "order_date": "2017-11-24", "step": 0, "tool": "deterministic_integrity_check", "row_count": 1, "sql": "SELECT COUNT(*) AS orders_day, COUNT(DISTINCT EXTRACT(HOUR FROM order_purchase_timestamp)) AS active_hours FROM mart.fact_orders WHERE order_date = '2017-11-24';"},
        {"anomaly_id": 101, "order_date": "2017-11-24", "step": 1, "tool": "slice_kpi_by_dimension_tool", "row_count": 10, "sql": "WITH seg_orders AS (SELECT oi.order_date, p.category_en AS segment, oi.order_id, f.is_canceled, SUM(oi.line_total) AS order_seg_gmv FROM mart.fact_order_items oi JOIN mart.fact_orders f ON oi.order_id = f.order_id JOIN mart.dim_product p ON oi.product_id = p.product_id WHERE oi.order_date = '2017-11-24' GROUP BY 1, 2, 3, 4) ..."},
        {"anomaly_id": 102, "order_date": "2018-02-26", "step": 0, "tool": "deterministic_integrity_check", "row_count": 1, "sql": "SELECT COUNT(*) AS orders_day, COUNT(DISTINCT EXTRACT(HOUR FROM order_purchase_timestamp)) AS active_hours FROM mart.fact_orders WHERE order_date = '2018-02-26';"},
        {"anomaly_id": 102, "order_date": "2018-02-26", "step": 1, "tool": "slice_kpi_by_dimension_tool", "row_count": 10, "sql": "WITH target AS (SELECT c.customer_state AS segment, ROUND(100.0 * SUM(f.is_late_delivery) / NULLIF(COUNT(*) FILTER (WHERE f.order_status='delivered'), 0), 2) AS target_late_pct FROM mart.fact_orders f JOIN mart.dim_customer c ON f.customer_id = c.customer_id WHERE f.order_date = '2018-02-26' GROUP BY 1) ..."},
        {"anomaly_id": 103, "order_date": "2018-03-05", "step": 1, "tool": "slice_kpi_by_dimension_tool", "row_count": 5, "sql": "WITH target AS (SELECT c.macro_region AS segment, ROUND(AVG(f.avg_review_score)::NUMERIC, 2) AS target_review FROM mart.fact_orders f JOIN mart.dim_customer c ON f.customer_id = c.customer_id WHERE f.order_date = '2018-03-05' GROUP BY 1) ..."},
        {"anomaly_id": 104, "order_date": "2018-04-17", "step": 1, "tool": "slice_kpi_by_dimension_tool", "row_count": 10, "sql": "WITH seg_orders AS (SELECT oi.order_date, p.category_en AS segment, oi.order_id, f.is_canceled FROM mart.fact_order_items oi JOIN mart.fact_orders f ON oi.order_id = f.order_id JOIN mart.dim_product p ON oi.product_id = p.product_id WHERE oi.order_date = '2018-04-17' GROUP BY 1, 2, 3, 4) ..."},
        {"anomaly_id": 105, "order_date": "2018-05-11", "step": 1, "tool": "slice_kpi_by_dimension_tool", "row_count": 10, "sql": "WITH seg_orders AS (SELECT oi.order_date, p.category_en AS segment, oi.order_id, f.is_canceled, SUM(oi.line_total) AS order_seg_gmv FROM mart.fact_order_items oi JOIN mart.fact_orders f ON oi.order_id = f.order_id JOIN mart.dim_product p ON oi.product_id = p.product_id WHERE oi.order_date = '2018-05-11' GROUP BY 1, 2, 3, 4) ..."},
    ]
    return ledgers, daily_kpis, sql_logs


def fetch_postgres_data():
    if psycopg2 is None:
        raise ModuleNotFoundError(
            "psycopg2 is not installed. Run 'pip install -r requirements.txt' or pass '--demo'."
        )
    pw = os.getenv("PG_PASSWORD")
    if not pw or pw == "your_postgres_password_here":
        raise RuntimeError(
            "PG_PASSWORD is not configured. Set PG_PASSWORD in .env or run with '--demo'."
        )
    conn = psycopg2.connect(
        host=os.getenv("PG_HOST", "localhost"),
        port=os.getenv("PG_PORT", "5432"),
        dbname=os.getenv("PG_DB", "olist_rca"),
        user=os.getenv("PG_USER", "postgres"),
        password=pw,
    )
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM agent.vw_rca_ledger_pbi ORDER BY order_date DESC;")
            ledgers = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT order_date, total_orders, gmv, aov, late_delivery_rate_pct,
                       cancellation_rate_pct, avg_review_score
                FROM mart.daily_kpi_summary
                ORDER BY order_date DESC
                LIMIT 60;
                """
            )
            daily_kpis = list(reversed([dict(r) for r in cur.fetchall()]))

            cur.execute(
                """
                SELECT anomaly_id, order_date, executed_sql_queries
                FROM agent.rca_evidence_ledger
                ORDER BY order_date DESC;
                """
            )
            sql_logs = []
            for row in cur.fetchall():
                for entry in row["executed_sql_queries"] or []:
                    sql_logs.append(
                        {
                            "anomaly_id": row["anomaly_id"],
                            "order_date": str(row["order_date"]),
                            "step": entry.get("step", 0),
                            "tool": entry.get("tool", ""),
                            "row_count": entry.get("row_count", 1),
                            "sql": entry.get("sql", ""),
                        }
                    )
        return ledgers, daily_kpis, sql_logs
    finally:
        conn.close()


def _style_header_row(ws, row_idx: int, col_count: int):
    border = _thin_border()
    fill = PatternFill("solid", fgColor=NAVY)
    font = Font(name="Calibri", size=11, bold=True, color=WHITE)
    for col in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=col)
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    ws.row_dimensions[row_idx].height = 28


def build_workbook(ledgers: list[dict], daily_kpis: list[dict], sql_logs: list[dict], output_path: Path):
    if openpyxl is None:
        raise ModuleNotFoundError("openpyxl is not installed. Run: pip install -r requirements.txt")

    border = _thin_border()
    wb = openpyxl.Workbook()

    # TAB 1: Executive_Summary
    ws_sum = wb.active
    ws_sum.title = "Executive_Summary"
    ws_sum.views.sheetView[0].showGridLines = False

    ws_sum.merge_cells("A1:G1")
    ws_sum["A1"] = "OLIST AUTONOMOUS KPI ANOMALY & RCA — WEEKLY OPS COMMAND WORKBOOK"
    ws_sum["A1"].font = Font(name="Calibri", size=15, bold=True, color=WHITE)
    ws_sum["A1"].fill = PatternFill("solid", fgColor=NAVY)
    ws_sum["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws_sum.row_dimensions[1].height = 34

    ws_sum.merge_cells("A2:G2")
    ws_sum["A2"] = f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')} | All summary metrics below use live Excel formulas linked to RCA_Action_Log"
    ws_sum["A2"].font = Font(name="Calibri", size=10, italic=True, color="333333")
    ws_sum["A2"].fill = PatternFill("solid", fgColor=SUB_BG)
    ws_sum.row_dimensions[2].height = 20

    last_log_row = max(5, 4 + len(ledgers))

    ws_sum["A4"] = "Executive Operations Metric"
    ws_sum["B4"] = "Live Value"
    ws_sum["C4"] = "Governance Notes"
    _style_header_row(ws_sum, 4, 3)

    summary_rows = [
        ("Total Investigated Anomalies", f"=COUNTA(RCA_Action_Log!A5:A{last_log_row})", "Count of completed AI root-cause investigations"),
        ("Critical Severity Incidents", f'=COUNTIF(RCA_Action_Log!I5:I{last_log_row},"CRITICAL")', "Requires same-day ops owner review"),
        ("Adverse Operational Incidents", f'=COUNTIF(RCA_Action_Log!J5:J{last_log_row},"ADVERSE")', "Negative business impact (drops in GMV/review or spikes in late/cancel)"),
        ("Pending Human Sign-Off", f'=COUNTIF(RCA_Action_Log!Q5:Q{last_log_row},"PENDING_REVIEW")', "HITL governance queue awaiting approval"),
        ("Approved Ledgers", f'=COUNTIF(RCA_Action_Log!Q5:Q{last_log_row},"APPROVED")', "Verified by analyst for stakeholder distribution"),
        ("Average AI Confidence Score", f"=IFERROR(AVERAGE(RCA_Action_Log!M5:M{last_log_row}),0)", "Mean confidence across all investigated anomalies"),
    ]
    for offset, (label, formula, note) in enumerate(summary_rows, start=5):
        ws_sum.cell(offset, 1, label).font = Font(name="Calibri", size=11, bold=True)
        val_cell = ws_sum.cell(offset, 2, formula)
        val_cell.font = Font(name="Calibri", size=11, bold=True, color=NAVY)
        val_cell.alignment = Alignment(horizontal="center")
        val_cell.number_format = "0.0%" if "Confidence" in label else "#,##0"
        ws_sum.cell(offset, 3, note).font = Font(name="Calibri", size=10, color="555555")
        fill = PatternFill("solid", fgColor=ZEBRA if offset % 2 == 0 else WHITE)
        for c in range(1, 4):
            ws_sum.cell(offset, c).fill = fill
            ws_sum.cell(offset, c).border = border
        ws_sum.row_dimensions[offset].height = 22

    ws_sum["A13"] = "Root-Cause Category"
    ws_sum["B13"] = "Incident Count"
    ws_sum["C13"] = "Share of Total"
    _style_header_row(ws_sum, 13, 3)

    categories = [
        "DATA_PIPELINE_ISSUE",
        "LOGISTICS_DELIVERY",
        "DEMAND_SURGE",
        "SELLER_OR_CATEGORY_SHIFT",
        "CANCELLATION_SPIKE",
        "MIXED_OR_INCONCLUSIVE",
    ]
    for idx, cat in enumerate(categories, start=14):
        ws_sum.cell(idx, 1, cat).font = Font(name="Calibri", size=10, bold=True)
        c_cnt = ws_sum.cell(idx, 2, f'=COUNTIF(RCA_Action_Log!$K$5:$K${last_log_row},A{idx})')
        c_cnt.number_format = "#,##0"
        c_cnt.alignment = Alignment(horizontal="center")
        c_pct = ws_sum.cell(idx, 3, f"=IF($B$5=0,0,B{idx}/$B$5)")
        c_pct.number_format = "0.0%"
        c_pct.alignment = Alignment(horizontal="center")
        for c in range(1, 4):
            ws_sum.cell(idx, c).border = border
            ws_sum.cell(idx, c).fill = PatternFill("solid", fgColor=ZEBRA if idx % 2 == 0 else WHITE)

    ws_sum.cell(20, 1, "TOTAL").font = Font(name="Calibri", size=10, bold=True)
    ws_sum.cell(20, 2, "=SUM(B14:B19)").font = Font(name="Calibri", size=10, bold=True)
    ws_sum.cell(20, 2).number_format = "#,##0"
    ws_sum.cell(20, 2).alignment = Alignment(horizontal="center")
    ws_sum.cell(20, 3, "=SUM(C14:C19)").font = Font(name="Calibri", size=10, bold=True)
    ws_sum.cell(20, 3).number_format = "0.0%"
    ws_sum.cell(20, 3).alignment = Alignment(horizontal="center")
    for c in range(1, 4):
        ws_sum.cell(20, c).fill = PatternFill("solid", fgColor=SUB_BG)
        ws_sum.cell(20, c).border = border

    bar = BarChart()
    bar.type = "col"
    bar.style = 10
    bar.title = "Investigated Anomalies by Root-Cause Category"
    bar.y_axis.title = "Incidents"
    bar.legend = None
    bar.add_data(Reference(ws_sum, min_col=2, min_row=13, max_row=19), titles_from_data=True)
    bar.set_categories(Reference(ws_sum, min_col=1, min_row=14, max_row=19))
    bar.width = 16
    bar.height = 10
    ws_sum.add_chart(bar, "E4")

    ws_sum.column_dimensions["A"].width = 30
    ws_sum.column_dimensions["B"].width = 16
    ws_sum.column_dimensions["C"].width = 48
    ws_sum.column_dimensions["D"].width = 4

    # TAB 2: RCA_Action_Log
    ws_log = wb.create_sheet("RCA_Action_Log")
    ws_log.freeze_panes = "D5"

    ws_log.merge_cells("A1:S1")
    ws_log["A1"] = "AI ROOT-CAUSE EVIDENCE & HUMAN SIGN-OFF TRACKER (BLUE COLUMNS = EDITABLE OPS INPUTS)"
    ws_log["A1"].font = Font(name="Calibri", size=13, bold=True, color=WHITE)
    ws_log["A1"].fill = PatternFill("solid", fgColor=SLATE)
    ws_log["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws_log.row_dimensions[1].height = 28

    headers = [
        "Anomaly ID", "Order Date", "KPI", "Actual Value", "28d Baseline",
        "Variance (Formula)", "Variance % (Formula)", "Z-Score", "Severity",
        "Impact", "Root-Cause Category", "Pipeline Health", "Confidence",
        "Primary Driver", "AI Executive Summary", "Assigned Owner",
        "HITL Review Status", "Action Status", "Reviewer Notes",
    ]
    for col_idx, text in enumerate(headers, start=1):
        ws_log.cell(4, col_idx, text)
    _style_header_row(ws_log, 4, len(headers))

    for idx, row in enumerate(ledgers, start=5):
        values = [
            row["anomaly_id"],
            str(row["order_date"]),
            row["kpi_name"],
            float(row["actual_value"]),
            float(row["expected_median"] or 0),
            f"=D{idx}-E{idx}",
            f"=IF(E{idx}=0,0,(D{idx}-E{idx})/E{idx})",
            float(row["z_score"] or 0),
            row["severity"],
            row["business_impact"],
            row["root_cause_category"],
            row["pipeline_health_status"],
            float(row["confidence_score"] or 0),
            row.get("primary_driver_entity") or "",
            row.get("executive_summary") or "",
            "",
            row.get("review_status") or "PENDING_REVIEW",
            "OPEN" if row.get("review_status") != "APPROVED" else "IN_PROGRESS",
            row.get("reviewer_notes") or "",
        ]
        row_fill = PatternFill("solid", fgColor=ZEBRA if idx % 2 == 0 else WHITE)
        input_fill = PatternFill("solid", fgColor=INPUT_BG)

        for c_idx, val in enumerate(values, start=1):
            cell = ws_log.cell(idx, c_idx, val)
            cell.font = Font(name="Calibri", size=10)
            cell.border = border
            cell.fill = input_fill if c_idx >= 16 else row_fill
            cell.alignment = Alignment(
                vertical="top",
                horizontal="left" if c_idx in (3, 11, 14, 15, 16, 19) else "center",
                wrap_text=c_idx in (14, 15, 19),
            )
            if c_idx in (4, 5, 6):
                cell.number_format = "#,##0.00"
            elif c_idx in (7, 13):
                cell.number_format = "0.0%"
            elif c_idx == 8:
                cell.number_format = "0.00"
        ws_log.row_dimensions[idx].height = 42

    dv_review = DataValidation(type="list", formula1='"PENDING_REVIEW,APPROVED,REJECTED,NEEDS_EDIT"', allow_blank=False)
    dv_action = DataValidation(type="list", formula1='"OPEN,IN_PROGRESS,RESOLVED,DISMISSED"', allow_blank=False)
    ws_log.add_data_validation(dv_review)
    ws_log.add_data_validation(dv_action)
    dv_review.add(f"Q5:Q{last_log_row + 20}")
    dv_action.add(f"R5:R{last_log_row + 20}")

    ws_log.conditional_formatting.add(
        f"I5:I{last_log_row + 20}",
        CellIsRule(operator="equal", formula=['"CRITICAL"'], fill=PatternFill("solid", fgColor="F8D7DA"), font=Font(bold=True, color="842029")),
    )
    ws_log.conditional_formatting.add(
        f"I5:I{last_log_row + 20}",
        CellIsRule(operator="equal", formula=['"HIGH"'], fill=PatternFill("solid", fgColor="FFF3CD"), font=Font(bold=True, color="664D03")),
    )
    ws_log.conditional_formatting.add(
        f"Q5:Q{last_log_row + 20}",
        CellIsRule(operator="equal", formula=['"APPROVED"'], fill=PatternFill("solid", fgColor="D1E7DD"), font=Font(bold=True, color="0F5132")),
    )

    ws_log.auto_filter.ref = f"A4:S{last_log_row}"
    col_widths = [12, 13, 22, 14, 14, 16, 16, 10, 12, 12, 24, 18, 12, 28, 48, 18, 18, 15, 30]
    for i, w in enumerate(col_widths, start=1):
        ws_log.column_dimensions[get_column_letter(i)].width = w

    # TAB 3: KPI_Daily_Snapshot
    ws_kpi = wb.create_sheet("KPI_Daily_Snapshot")
    ws_kpi.freeze_panes = "B2"

    kpi_headers = [
        "Order Date", "Total Orders", "GMV (R$)", "7D Rolling GMV (Formula)",
        "AOV (R$)", "Late Delivery %", "Cancellation %", "Avg Review Score",
    ]
    for c_idx, h in enumerate(kpi_headers, start=1):
        ws_kpi.cell(1, c_idx, h)
    _style_header_row(ws_kpi, 1, len(kpi_headers))

    for idx, r in enumerate(daily_kpis, start=2):
        win_start = max(2, idx - 6)
        vals = [
            str(r["order_date"]),
            int(r["total_orders"] or 0),
            float(r["gmv"] or 0),
            f"=AVERAGE(C{win_start}:C{idx})",
            float(r["aov"] or 0),
            float(r["late_delivery_rate_pct"] or 0) / 100.0,
            float(r["cancellation_rate_pct"] or 0) / 100.0,
            float(r["avg_review_score"] or 0),
        ]
        for c_idx, v in enumerate(vals, start=1):
            cell = ws_kpi.cell(idx, c_idx, v)
            cell.border = border
            cell.font = Font(name="Calibri", size=10)
            cell.alignment = Alignment(horizontal="center")
            if c_idx == 2:
                cell.number_format = "#,##0"
            elif c_idx in (3, 4, 5):
                cell.number_format = "#,##0.00"
            elif c_idx in (6, 7):
                cell.number_format = "0.0%"
            elif c_idx == 8:
                cell.number_format = "0.00"

    last_kpi_row = max(2, 1 + len(daily_kpis))
    line = LineChart()
    line.title = "Daily GMV vs 7-Day Rolling Baseline"
    line.style = 12
    line.y_axis.title = "GMV (R$)"
    line.add_data(Reference(ws_kpi, min_col=3, max_col=4, min_row=1, max_row=last_kpi_row), titles_from_data=True)
    line.set_categories(Reference(ws_kpi, min_col=1, min_row=2, max_row=last_kpi_row))
    line.width = 18
    line.height = 10
    ws_kpi.add_chart(line, "J2")

    for i, w in enumerate([14, 14, 16, 22, 13, 16, 16, 17], start=1):
        ws_kpi.column_dimensions[get_column_letter(i)].width = w

    # TAB 4: SQL_Audit_Trail
    ws_sql = wb.create_sheet("SQL_Audit_Trail")
    ws_sql.freeze_panes = "A2"

    sql_headers = ["Anomaly ID", "Order Date", "Step #", "Tool Name", "Rows Returned", "Executed Read-Only SQL"]
    for c_idx, h in enumerate(sql_headers, start=1):
        ws_sql.cell(1, c_idx, h)
    _style_header_row(ws_sql, 1, len(sql_headers))

    for idx, entry in enumerate(sql_logs, start=2):
        vals = [
            entry["anomaly_id"], entry["order_date"], entry["step"],
            entry["tool"], entry["row_count"], entry["sql"],
        ]
        for c_idx, v in enumerate(vals, start=1):
            cell = ws_sql.cell(idx, c_idx, v)
            cell.border = border
            cell.font = Font(name="Consolas" if c_idx == 6 else "Calibri", size=9 if c_idx == 6 else 10)
            cell.alignment = Alignment(vertical="top", horizontal="left" if c_idx in (4, 6) else "center", wrap_text=(c_idx == 6))
        ws_sql.row_dimensions[idx].height = 36

    for i, w in enumerate([12, 13, 10, 30, 15, 95], start=1):
        ws_sql.column_dimensions[get_column_letter(i)].width = w

    wb.save(output_path)
    print(f"Saved executive Excel workbook -> {output_path}")


def main():
    parser = argparse.ArgumentParser(description="Export Weekly Ops Action & Sign-Off Excel Workbook")
    parser.add_argument("--demo", action="store_true", help="Generate sample workbook using demo data (no PostgreSQL needed)")
    parser.add_argument("--output", type=str, default="", help="Custom output .xlsx path")
    args = parser.parse_args()

    if args.demo:
        ledgers, daily_kpis, sql_logs = get_demo_data()
        out_path = Path(args.output) if args.output else EXPORTS_DIR / "sample_weekly_ops_action_tracker.xlsx"
    else:
        ledgers, daily_kpis, sql_logs = fetch_postgres_data()
        if not ledgers:
            print("No investigated ledgers found in PostgreSQL yet. Run Phase 3 first or use --demo.")
            return
        stamp = datetime.now().strftime("%Y%m%d")
        out_path = Path(args.output) if args.output else EXPORTS_DIR / f"weekly_ops_action_tracker_{stamp}.xlsx"

    build_workbook(ledgers, daily_kpis, sql_logs, out_path)


if __name__ == "__main__":
    main()
