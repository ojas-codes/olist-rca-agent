-- Phase 1 Verification Checks
SELECT 'raw.orders' AS tbl, COUNT(*) AS rows FROM raw.orders
UNION ALL SELECT 'raw.order_items', COUNT(*) FROM raw.order_items
UNION ALL SELECT 'mart.fact_orders', COUNT(*) FROM mart.fact_orders
UNION ALL SELECT 'mart.daily_kpi_summary', COUNT(*) FROM mart.daily_kpi_summary;

SELECT
    COUNT(*) AS total_orders,
    COUNT(*) FILTER (WHERE order_status = 'delivered') AS delivered_orders,
    ROUND(AVG(delivery_days)::NUMERIC, 2) AS avg_delivery_days,
    ROUND(100.0 * SUM(is_late_delivery) / NULLIF(COUNT(*) FILTER (WHERE order_status = 'delivered'), 0), 2) AS late_delivery_pct
FROM mart.fact_orders;
