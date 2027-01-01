# Phase 2: Refined Deterministic Anomaly Detector (Rolling Median/MAD + IQR + Weekend Split + Materiality)
import os
import numpy as np
import pandas as pd
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

load_dotenv()

ACTIVE_START_DATE = "2017-01-15"
ACTIVE_END_DATE = "2018-08-20"

DEFAULT_WINDOW = 28
DEFAULT_MIN_PERIODS = 14
WEEKDAY_WINDOW, WEEKDAY_MIN_PERIODS = 20, 10
WEEKEND_WINDOW, WEEKEND_MIN_PERIODS = 8, 4

MIN_DAILY_ORDERS = 50
Z_THRESHOLD = 3.0
EXTREME_Z_THRESHOLD = 4.0
IQR_MULTIPLIER = 1.75

KPI_CONFIG = {
    "gmv": {"higher_is_better": True, "min_abs_delta": 8000.0, "split_by_weekend": True},
    "aov": {"higher_is_better": True, "min_abs_delta": 25.0, "split_by_weekend": False},
    "avg_review_score": {"higher_is_better": True, "min_abs_delta": 0.25, "split_by_weekend": False},
    "late_delivery_rate_pct": {"higher_is_better": False, "min_abs_delta": 4.0, "split_by_weekend": False},
    "cancellation_rate_pct": {"higher_is_better": False, "min_abs_delta": 1.5, "split_by_weekend": False},
}


def get_connection():
    return psycopg2.connect(
        host=os.getenv("PG_HOST", "localhost"),
        port=os.getenv("PG_PORT", "5432"),
        dbname=os.getenv("PG_DB", "olist_rca"),
        user=os.getenv("PG_USER", "postgres"),
        password=os.getenv("PG_PASSWORD"),
    )


def fetch_daily_kpis(conn) -> pd.DataFrame:
    query = """
        SELECT
            order_date, total_orders, gmv, aov,
            cancellation_rate_pct, late_delivery_rate_pct, avg_review_score
        FROM mart.daily_kpi_summary
        WHERE order_date BETWEEN %s AND %s
        ORDER BY order_date ASC;
    """
    with conn.cursor() as cur:
        cur.execute(query, (ACTIVE_START_DATE, ACTIVE_END_DATE))
        rows = cur.fetchall()
        columns = [desc[0] for desc in cur.description]

    df = pd.DataFrame(rows, columns=columns)
    dt = pd.to_datetime(df["order_date"])
    df["order_date"] = dt.dt.date
    df["is_weekend"] = dt.dt.dayofweek >= 5
    df["total_orders"] = pd.to_numeric(df["total_orders"], errors="coerce").fillna(0).astype(int)

    for kpi in KPI_CONFIG:
        df[kpi] = pd.to_numeric(df[kpi], errors="coerce")
    return df


def classify_severity(abs_z: float) -> str:
    if abs_z >= 4.5:
        return "CRITICAL"
    if abs_z >= 3.5:
        return "HIGH"
    return "MEDIUM"


def _rolling_mad(arr: np.ndarray) -> float:
    med = np.median(arr)
    return float(np.median(np.abs(arr - med)))


def _score_slice(sub_df: pd.DataFrame, kpi: str, cfg: dict, window: int, min_periods: int) -> list[tuple]:
    sub = sub_df.sort_values("order_date").reset_index(drop=True)
    series = sub[kpi]
    shifted = series.shift(1)

    rolling_mean = shifted.rolling(window=window, min_periods=min_periods).mean()
    rolling_std = shifted.rolling(window=window, min_periods=min_periods).std(ddof=1)
    rolling_median = shifted.rolling(window=window, min_periods=min_periods).median()
    rolling_mad = shifted.rolling(window=window, min_periods=min_periods).apply(_rolling_mad, raw=True)
    q1 = shifted.rolling(window=window, min_periods=min_periods).quantile(0.25)
    q3 = shifted.rolling(window=window, min_periods=min_periods).quantile(0.75)

    iqr = q3 - q1
    iqr_lower = q1 - (IQR_MULTIPLIER * iqr)
    iqr_upper = q3 + (IQR_MULTIPLIER * iqr)
    robust_scale = 1.4826 * rolling_mad

    records = []
    for idx in range(len(sub)):
        total_orders = int(sub.loc[idx, "total_orders"])
        actual = series.iloc[idx]
        mean_val = rolling_mean.iloc[idx]
        med_val = rolling_median.iloc[idx]
        std_val = rolling_std.iloc[idx]
        r_scale = robust_scale.iloc[idx]
        low_val = iqr_lower.iloc[idx]
        high_val = iqr_upper.iloc[idx]

        if total_orders < MIN_DAILY_ORDERS or pd.isna(actual) or pd.isna(med_val):
            continue

        if pd.notna(r_scale) and r_scale > 0:
            z_val = (float(actual) - float(med_val)) / float(r_scale)
            baseline_ref = float(med_val)
            spread_logged = float(r_scale)
        elif pd.notna(std_val) and std_val > 0:
            z_val = (float(actual) - float(mean_val)) / float(std_val)
            baseline_ref = float(mean_val)
            spread_logged = float(std_val)
        else:
            continue

        if abs(float(actual) - baseline_ref) < cfg["min_abs_delta"]:
            continue

        abs_z = abs(z_val)
        is_z_breach = abs_z >= Z_THRESHOLD
        is_iqr_breach = bool(actual < low_val or actual > high_val)

        if is_z_breach and is_iqr_breach:
            method = "ROBUST_Z_AND_IQR"
        elif abs_z >= EXTREME_Z_THRESHOLD:
            method = "EXTREME_ROBUST_Z"
        else:
            continue

        direction = "SPIKE" if z_val > 0 else "DROP"
        if cfg["higher_is_better"]:
            business_impact = "ADVERSE" if direction == "DROP" else "FAVORABLE"
        else:
            business_impact = "ADVERSE" if direction == "SPIKE" else "FAVORABLE"

        pct_dev = ((float(actual) - baseline_ref) / baseline_ref) * 100.0 if baseline_ref != 0 else None

        records.append(
            (
                sub.loc[idx, "order_date"],
                kpi,
                round(float(actual), 4),
                round(float(mean_val), 4),
                round(float(med_val), 4),
                round(spread_logged, 4),
                round(float(low_val), 4),
                round(float(high_val), 4),
                round(float(z_val), 3),
                round(float(pct_dev), 2) if pct_dev is not None else None,
                direction,
                business_impact,
                method,
                classify_severity(abs_z),
                total_orders,
            )
        )
    return records


def detect_kpi_anomalies(df: pd.DataFrame, kpi: str, cfg: dict) -> list[tuple]:
    if cfg.get("split_by_weekend"):
        weekday_recs = _score_slice(df[~df["is_weekend"]], kpi, cfg, WEEKDAY_WINDOW, WEEKDAY_MIN_PERIODS)
        weekend_recs = _score_slice(df[df["is_weekend"]], kpi, cfg, WEEKEND_WINDOW, WEEKEND_MIN_PERIODS)
        return sorted(weekday_recs + weekend_recs, key=lambda r: r[0])
    return _score_slice(df, kpi, cfg, DEFAULT_WINDOW, DEFAULT_MIN_PERIODS)


def refresh_pending_anomalies(conn, records: list[tuple]) -> int:
    upsert_sql = """
        INSERT INTO agent.anomaly_events (
            order_date, kpi_name, actual_value, expected_mean, expected_median,
            rolling_std, iqr_lower, iqr_upper, z_score, pct_deviation,
            direction, business_impact, detection_method, severity, total_orders_day
        )
        VALUES %s
        ON CONFLICT (order_date, kpi_name) DO UPDATE SET
            actual_value     = EXCLUDED.actual_value,
            expected_mean    = EXCLUDED.expected_mean,
            expected_median  = EXCLUDED.expected_median,
            rolling_std      = EXCLUDED.rolling_std,
            iqr_lower        = EXCLUDED.iqr_lower,
            iqr_upper        = EXCLUDED.iqr_upper,
            z_score          = EXCLUDED.z_score,
            pct_deviation    = EXCLUDED.pct_deviation,
            direction        = EXCLUDED.direction,
            business_impact  = EXCLUDED.business_impact,
            detection_method = EXCLUDED.detection_method,
            severity         = EXCLUDED.severity,
            total_orders_day = EXCLUDED.total_orders_day,
            detected_at      = NOW();
    """
    with conn.cursor() as cur:
        cur.execute("DELETE FROM agent.anomaly_events WHERE investigation_status = 'PENDING';")
        if records:
            execute_values(cur, upsert_sql, records)
    conn.commit()
    return len(records)


def main():
    conn = get_connection()
    try:
        df = fetch_daily_kpis(conn)
        print(f"Loaded {len(df)} daily KPI rows ({df['order_date'].min()} to {df['order_date'].max()}).")

        all_records = []
        for kpi, cfg in KPI_CONFIG.items():
            found = detect_kpi_anomalies(df, kpi, cfg)
            all_records.extend(found)
            adverse = sum(1 for r in found if r[11] == "ADVERSE")
            print(f"  {kpi:<25} -> {len(found):>3} total ({adverse:>2} ADVERSE)")

        inserted = refresh_pending_anomalies(conn, all_records)
        print(f"\nRefreshed {inserted} anomaly events in agent.anomaly_events.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
