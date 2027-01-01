# Phase 3: Read-Only PostgreSQL Tools & Pipeline Integrity Checker
import os
import re
from datetime import date
from decimal import Decimal
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv()

FORBIDDEN_SQL_PATTERN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|COPY|EXECUTE|CALL|DO|PG_SLEEP)\b",
    re.IGNORECASE,
)

ORDER_GRAIN_DIMS = {
    "customer_state": ("c.customer_state", "JOIN mart.dim_customer c ON f.customer_id = c.customer_id"),
    "macro_region": ("c.macro_region", "JOIN mart.dim_customer c ON f.customer_id = c.customer_id"),
    "payment_types": ("COALESCE(f.payment_types, 'unknown')", ""),
}

ITEM_GRAIN_DIMS = {
    "category_en": ("p.category_en", "JOIN mart.dim_product p ON oi.product_id = p.product_id"),
    "seller_id": ("oi.seller_id", ""),
    "seller_state": ("s.seller_state", "JOIN mart.dim_seller s ON oi.seller_id = s.seller_id"),
}


def _to_jsonable(val):
    if isinstance(val, Decimal):
        return float(val)
    if isinstance(val, date):
        return val.isoformat()
    return val


def get_ro_connection():
    return psycopg2.connect(
        host=os.getenv("PG_HOST", "localhost"),
        port=os.getenv("PG_PORT", "5432"),
        dbname=os.getenv("PG_DB", "olist_rca"),
        user=os.getenv("PG_RO_USER", "rca_agent_ro"),
        password=os.getenv("PG_RO_PASSWORD", "change_me_local_dev"),
        options="-c default_transaction_read_only=on -c statement_timeout=5000",
    )


def execute_ro_query(sql: str, params: tuple | None = None, max_rows: int = 50) -> list[dict]:
    conn = get_ro_connection()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params)
            rows = cur.fetchmany(max_rows)
        return [{k: _to_jsonable(v) for k, v in dict(r).items()} for r in rows]
    finally:
        conn.close()


def run_deterministic_integrity_check(order_date: str) -> dict:
    sql = """
        WITH target AS (
            SELECT
                COUNT(*) AS orders_day,
                COUNT(DISTINCT EXTRACT(HOUR FROM order_purchase_timestamp)) AS active_hours,
                COUNT(*) FILTER (WHERE item_count = 0) AS orders_without_items,
                ROUND(100.0 * COUNT(*) FILTER (WHERE avg_review_score IS NULL) / NULLIF(COUNT(*), 0), 2) AS missing_review_pct,
                COUNT(*) FILTER (WHERE order_status = 'delivered') AS delivered_orders,
                COUNT(*) FILTER (WHERE is_canceled = 1) AS canceled_orders
            FROM mart.fact_orders
            WHERE order_date = %s::DATE
        ),
        baseline AS (
            SELECT
                ROUND(AVG(daily_cnt), 2) AS baseline_28d_avg_orders,
                MIN(daily_cnt) AS baseline_28d_min_orders,
                ROUND(AVG(active_hrs), 2) AS baseline_28d_avg_hours
            FROM (
                SELECT
                    order_date,
                    COUNT(*) AS daily_cnt,
                    COUNT(DISTINCT EXTRACT(HOUR FROM order_purchase_timestamp)) AS active_hrs
                FROM mart.fact_orders
                WHERE order_date >= (%s::DATE - INTERVAL '28 days')
                  AND order_date < %s::DATE
                GROUP BY order_date
            ) b
        )
        SELECT t.*, b.* FROM target t CROSS JOIN baseline b;
    """
    rows = execute_ro_query(sql, (order_date, order_date, order_date), max_rows=1)
    metrics = rows[0] if rows else {}

    active_hours = metrics.get("active_hours") or 0
    orders_day = metrics.get("orders_day") or 0
    base_orders = metrics.get("baseline_28d_avg_orders") or 0
    orders_without_items = metrics.get("orders_without_items") or 0

    flags = []
    if orders_day == 0:
        health = "MISSING_DATA"
        flags.append("Zero orders found on target date.")
    elif active_hours <= 16:
        health = "SUSPECT_PARTIAL_LOAD"
        flags.append(
            f"Only {active_hours}/24 hours have order timestamps (baseline avg: {metrics.get('baseline_28d_avg_hours')})."
        )
    elif base_orders > 0 and (orders_without_items / max(orders_day, 1)) >= 0.05:
        health = "SUSPECT_PARTIAL_LOAD"
        flags.append(f"{orders_without_items} orders have 0 line items (>=5% threshold).")
    else:
        health = "HEALTHY"

    return {
        "pipeline_health_status": health,
        "flags": flags,
        "metrics": metrics,
        "executed_sql": sql.strip().replace("%s", f"'{order_date}'"),
    }


def slice_kpi_by_dimension(order_date: str, dimension: str, top_n: int = 10) -> dict:
    top_n = max(1, min(int(top_n), 20))

    if dimension in ORDER_GRAIN_DIMS:
        dim_expr, join_sql = ORDER_GRAIN_DIMS[dimension]
        sql = f"""
            WITH target AS (
                SELECT
                    {dim_expr} AS segment,
                    COUNT(*) AS target_orders,
                    ROUND(SUM(f.gross_order_value) FILTER (WHERE f.is_canceled = 0)::NUMERIC, 2) AS target_gmv,
                    ROUND(AVG(f.gross_order_value) FILTER (WHERE f.is_canceled = 0)::NUMERIC, 2) AS target_aov,
                    ROUND(100.0 * SUM(f.is_late_delivery) / NULLIF(COUNT(*) FILTER (WHERE f.order_status = 'delivered'), 0), 2) AS target_late_pct,
                    ROUND(100.0 * SUM(f.is_canceled) / NULLIF(COUNT(*), 0), 2) AS target_cancel_pct,
                    ROUND(AVG(f.avg_review_score)::NUMERIC, 2) AS target_review
                FROM mart.fact_orders f
                {join_sql}
                WHERE f.order_date = %s::DATE
                GROUP BY 1
            ),
            baseline AS (
                SELECT
                    {dim_expr} AS segment,
                    ROUND(COUNT(*)::NUMERIC / 28.0, 2) AS base_daily_orders,
                    ROUND((SUM(f.gross_order_value) FILTER (WHERE f.is_canceled = 0))::NUMERIC / 28.0, 2) AS base_daily_gmv,
                    ROUND(AVG(f.gross_order_value) FILTER (WHERE f.is_canceled = 0)::NUMERIC, 2) AS base_aov,
                    ROUND(100.0 * SUM(f.is_late_delivery) / NULLIF(COUNT(*) FILTER (WHERE f.order_status = 'delivered'), 0), 2) AS base_late_pct,
                    ROUND(100.0 * SUM(f.is_canceled) / NULLIF(COUNT(*), 0), 2) AS base_cancel_pct,
                    ROUND(AVG(f.avg_review_score)::NUMERIC, 2) AS base_review
                FROM mart.fact_orders f
                {join_sql}
                WHERE f.order_date >= (%s::DATE - INTERVAL '28 days')
                  AND f.order_date < %s::DATE
                GROUP BY 1
            )
            SELECT
                COALESCE(t.segment, b.segment) AS segment,
                COALESCE(t.target_orders, 0) AS target_orders,
                COALESCE(b.base_daily_orders, 0) AS base_daily_orders,
                COALESCE(t.target_gmv, 0) AS target_gmv,
                COALESCE(b.base_daily_gmv, 0) AS base_daily_gmv,
                ROUND(COALESCE(t.target_gmv, 0) - COALESCE(b.base_daily_gmv, 0), 2) AS gmv_delta,
                t.target_aov, b.base_aov,
                t.target_late_pct, b.base_late_pct,
                t.target_cancel_pct, b.base_cancel_pct,
                t.target_review, b.base_review
            FROM target t
            FULL OUTER JOIN baseline b ON t.segment = b.segment
            ORDER BY ABS(COALESCE(t.target_gmv, 0) - COALESCE(b.base_daily_gmv, 0)) DESC
            LIMIT %s;
        """
        grain = "order_grain"
    elif dimension in ITEM_GRAIN_DIMS:
        dim_expr, join_sql = ITEM_GRAIN_DIMS[dimension]
        sql = f"""
            WITH target AS (
                SELECT
                    {dim_expr} AS segment,
                    COUNT(DISTINCT oi.order_id) AS target_orders,
                    COUNT(*) AS target_items,
                    ROUND(SUM(oi.line_total)::NUMERIC, 2) AS target_item_gmv,
                    ROUND(100.0 * SUM(f.is_late_delivery) / NULLIF(COUNT(*) FILTER (WHERE f.order_status = 'delivered'), 0), 2) AS target_late_pct,
                    ROUND(AVG(f.avg_review_score)::NUMERIC, 2) AS target_review
                FROM mart.fact_order_items oi
                JOIN mart.fact_orders f ON oi.order_id = f.order_id
                {join_sql}
                WHERE oi.order_date = %s::DATE
                GROUP BY 1
            ),
            baseline AS (
                SELECT
                    {dim_expr} AS segment,
                    ROUND(COUNT(DISTINCT oi.order_id)::NUMERIC / 28.0, 2) AS base_daily_orders,
                    ROUND(SUM(oi.line_total)::NUMERIC / 28.0, 2) AS base_daily_item_gmv,
                    ROUND(100.0 * SUM(f.is_late_delivery) / NULLIF(COUNT(*) FILTER (WHERE f.order_status = 'delivered'), 0), 2) AS base_late_pct,
                    ROUND(AVG(f.avg_review_score)::NUMERIC, 2) AS base_review
                FROM mart.fact_order_items oi
                JOIN mart.fact_orders f ON oi.order_id = f.order_id
                {join_sql}
                WHERE oi.order_date >= (%s::DATE - INTERVAL '28 days')
                  AND oi.order_date < %s::DATE
                GROUP BY 1
            )
            SELECT
                COALESCE(t.segment, b.segment) AS segment,
                COALESCE(t.target_orders, 0) AS target_orders,
                COALESCE(b.base_daily_orders, 0) AS base_daily_orders,
                COALESCE(t.target_item_gmv, 0) AS target_item_gmv,
                COALESCE(b.base_daily_item_gmv, 0) AS base_daily_item_gmv,
                ROUND(COALESCE(t.target_item_gmv, 0) - COALESCE(b.base_daily_item_gmv, 0), 2) AS item_gmv_delta,
                t.target_late_pct, b.base_late_pct,
                t.target_review, b.base_review
            FROM target t
            FULL OUTER JOIN baseline b ON t.segment = b.segment
            ORDER BY ABS(COALESCE(t.target_item_gmv, 0) - COALESCE(b.base_daily_item_gmv, 0)) DESC
            LIMIT %s;
        """
        grain = "line_item_grain"
    else:
        valid = list(ORDER_GRAIN_DIMS.keys()) + list(ITEM_GRAIN_DIMS.keys())
        return {"error": f"Invalid dimension '{dimension}'. Choose one of: {valid}"}

    rows = execute_ro_query(sql, (order_date, order_date, order_date, top_n), max_rows=top_n)
    rendered_sql = sql.strip().replace("%s", f"'{order_date}'", 3).replace("%s", str(top_n), 1)
    return {"dimension": dimension, "grain": grain, "rows": rows, "executed_sql": rendered_sql}


def run_safe_readonly_sql(query: str) -> dict:
    cleaned = query.strip().rstrip(";").strip()
    if not cleaned:
        return {"error": "Empty SQL query."}
    if ";" in cleaned:
        return {"error": "Multiple SQL statements are forbidden."}
    if not re.match(r"^(SELECT|WITH)\b", cleaned, re.IGNORECASE):
        return {"error": "Only SELECT or WITH queries are permitted."}
    if FORBIDDEN_SQL_PATTERN.search(cleaned):
        return {"error": "Query contains forbidden write or administrative SQL keywords."}

    bounded_sql = f"SELECT * FROM ({cleaned}) AS _agent_subq LIMIT 50;"
    try:
        rows = execute_ro_query(bounded_sql, max_rows=50)
        return {"row_count": len(rows), "rows": rows, "executed_sql": bounded_sql}
    except Exception as exc:
        return {"error": f"SQL execution error: {str(exc)}", "executed_sql": bounded_sql}
