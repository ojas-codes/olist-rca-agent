-- Phase 2: Anomaly Events Table
CREATE TABLE IF NOT EXISTS agent.anomaly_events (
    anomaly_id           SERIAL PRIMARY KEY,
    order_date           DATE NOT NULL,
    kpi_name             VARCHAR(64) NOT NULL,
    actual_value         NUMERIC(14, 4) NOT NULL,
    expected_mean        NUMERIC(14, 4),
    expected_median      NUMERIC(14, 4),
    rolling_std          NUMERIC(14, 4),
    iqr_lower            NUMERIC(14, 4),
    iqr_upper            NUMERIC(14, 4),
    z_score              NUMERIC(10, 3),
    pct_deviation        NUMERIC(12, 2),
    direction            VARCHAR(10) NOT NULL CHECK (direction IN ('SPIKE', 'DROP')),
    business_impact      VARCHAR(16) NOT NULL CHECK (business_impact IN ('ADVERSE', 'FAVORABLE')),
    detection_method     VARCHAR(32) NOT NULL,
    severity             VARCHAR(16) NOT NULL CHECK (severity IN ('MEDIUM', 'HIGH', 'CRITICAL')),
    total_orders_day     INT NOT NULL,
    investigation_status VARCHAR(20) NOT NULL DEFAULT 'PENDING'
                         CHECK (investigation_status IN ('PENDING', 'IN_PROGRESS', 'COMPLETED', 'DISMISSED')),
    detected_at          TIMESTAMP NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_anomaly_date_kpi UNIQUE (order_date, kpi_name)
);

CREATE INDEX IF NOT EXISTS idx_anomaly_date     ON agent.anomaly_events (order_date);
CREATE INDEX IF NOT EXISTS idx_anomaly_status   ON agent.anomaly_events (investigation_status);
CREATE INDEX IF NOT EXISTS idx_anomaly_severity ON agent.anomaly_events (severity);

GRANT SELECT ON agent.anomaly_events TO rca_agent_ro;
