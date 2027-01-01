-- Phase 2 Audit & Guardrail Checks
SELECT
    kpi_name,
    COUNT(*)                                              AS total_flags,
    COUNT(*) FILTER (WHERE business_impact = 'ADVERSE')   AS adverse_flags,
    COUNT(*) FILTER (WHERE business_impact = 'FAVORABLE') AS favorable_flags,
    COUNT(*) FILTER (WHERE severity = 'CRITICAL')         AS critical_flags,
    MIN(order_date)                                       AS earliest_flag,
    MAX(order_date)                                       AS latest_flag
FROM agent.anomaly_events
GROUP BY kpi_name
ORDER BY adverse_flags DESC;

SELECT
    order_date, kpi_name, ROUND(actual_value, 2) AS actual,
    ROUND(expected_median, 2) AS baseline_med, z_score, pct_deviation,
    direction, business_impact, severity
FROM agent.anomaly_events
ORDER BY ABS(z_score) DESC
LIMIT 15;

SELECT
    tbl,
    has_table_privilege('rca_agent_ro', tbl, 'SELECT') AS can_select,
    has_table_privilege('rca_agent_ro', tbl, 'INSERT') AS can_insert,
    has_table_privilege('rca_agent_ro', tbl, 'DELETE') AS can_delete
FROM (VALUES
    ('raw.orders'),
    ('mart.fact_orders'),
    ('mart.fact_order_items'),
    ('mart.daily_kpi_summary'),
    ('agent.anomaly_events'),
    ('agent.rca_evidence_ledger')
) AS t(tbl);
