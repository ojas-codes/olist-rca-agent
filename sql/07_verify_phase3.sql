-- Phase 3 Verification Checks
SELECT
    anomaly_id, order_date, kpi_name, root_cause_category,
    pipeline_health_status, confidence_score, primary_driver_entity,
    steps_taken, sql_query_count, review_status
FROM agent.vw_rca_ledger_pbi
ORDER BY created_at DESC;

SELECT
    COUNT(*) FILTER (WHERE steps_taken > 5) AS over_step_budget,
    COUNT(*) FILTER (WHERE jsonb_array_length(executed_sql_queries) < 1) AS missing_sql_audit
FROM agent.rca_evidence_ledger;
