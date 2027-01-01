-- Phase 3: Structured AI Evidence Ledger + Flattened Power BI View
CREATE TABLE IF NOT EXISTS agent.rca_evidence_ledger (
    ledger_id              SERIAL PRIMARY KEY,
    anomaly_id             INT NOT NULL UNIQUE REFERENCES agent.anomaly_events(anomaly_id) ON DELETE CASCADE,
    order_date             DATE NOT NULL,
    kpi_name               VARCHAR(64) NOT NULL,
    root_cause_category    VARCHAR(32) NOT NULL CHECK (
                               root_cause_category IN (
                                   'DATA_PIPELINE_ISSUE',
                                   'LOGISTICS_DELIVERY',
                                   'DEMAND_SURGE',
                                   'SELLER_OR_CATEGORY_SHIFT',
                                   'CANCELLATION_SPIKE',
                                   'MIXED_OR_INCONCLUSIVE'
                               )
                           ),
    pipeline_health_status VARCHAR(24) NOT NULL CHECK (
                               pipeline_health_status IN ('HEALTHY', 'SUSPECT_PARTIAL_LOAD', 'MISSING_DATA')
                           ),
    confidence_score       NUMERIC(4, 2) NOT NULL CHECK (confidence_score BETWEEN 0 AND 1),
    executive_summary      TEXT NOT NULL,
    primary_driver_entity  TEXT,
    confirmed_drivers      JSONB NOT NULL,
    hypotheses             JSONB NOT NULL,
    data_limitations       JSONB NOT NULL,
    next_tests             JSONB NOT NULL,
    executed_sql_queries   JSONB NOT NULL,
    steps_taken            INT NOT NULL,
    model_used             VARCHAR(64) NOT NULL,
    review_status          VARCHAR(20) NOT NULL DEFAULT 'PENDING_REVIEW'
                           CHECK (review_status IN ('PENDING_REVIEW', 'APPROVED', 'REJECTED', 'NEEDS_EDIT')),
    reviewer_notes         TEXT,
    created_at             TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ledger_date     ON agent.rca_evidence_ledger (order_date);
CREATE INDEX IF NOT EXISTS idx_ledger_category ON agent.rca_evidence_ledger (root_cause_category);
CREATE INDEX IF NOT EXISTS idx_ledger_review   ON agent.rca_evidence_ledger (review_status);

CREATE OR REPLACE VIEW agent.vw_rca_ledger_pbi AS
SELECT
    l.ledger_id,
    l.anomaly_id,
    l.order_date,
    l.kpi_name,
    a.actual_value,
    a.expected_median,
    a.z_score,
    a.pct_deviation,
    a.direction,
    a.business_impact,
    a.severity,
    l.root_cause_category,
    l.pipeline_health_status,
    l.confidence_score,
    l.executive_summary,
    l.primary_driver_entity,
    l.steps_taken,
    l.review_status,
    l.reviewer_notes,
    (
        SELECT STRING_AGG(
            '• ' || COALESCE(elem->>'finding', '') ||
            CASE
                WHEN COALESCE(elem->>'metric_evidence', '') <> ''
                THEN ' (' || (elem->>'metric_evidence') || ')'
                ELSE ''
            END,
            E'\n'
        )
        FROM jsonb_array_elements(l.confirmed_drivers) AS elem
    ) AS confirmed_drivers_text,
    (
        SELECT STRING_AGG('• ' || COALESCE(elem->>'hypothesis', ''), E'\n')
        FROM jsonb_array_elements(l.hypotheses) AS elem
    ) AS hypotheses_text,
    (
        SELECT STRING_AGG('• ' || COALESCE(elem, ''), E'\n')
        FROM jsonb_array_elements_text(l.data_limitations) AS elem
    ) AS data_limitations_text,
    (
        SELECT STRING_AGG('• ' || COALESCE(elem, ''), E'\n')
        FROM jsonb_array_elements_text(l.next_tests) AS elem
    ) AS next_tests_text,
    CASE
        WHEN jsonb_typeof(l.executed_sql_queries) = 'array'
        THEN jsonb_array_length(l.executed_sql_queries)
        ELSE 0
    END AS sql_query_count,
    l.model_used,
    l.created_at
FROM agent.rca_evidence_ledger l
JOIN agent.anomaly_events a ON l.anomaly_id = a.anomaly_id;

GRANT SELECT ON agent.rca_evidence_ledger, agent.vw_rca_ledger_pbi TO rca_agent_ro;
