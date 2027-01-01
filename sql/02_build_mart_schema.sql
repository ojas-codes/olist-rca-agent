-- Phase 1: Gold Star Schema + Daily KPI Summary Mart (Zero Join Fan-Out)

DROP TABLE IF EXISTS mart.dim_date CASCADE;
CREATE TABLE mart.dim_date AS
SELECT
    d::DATE                              AS date_key,
    EXTRACT(YEAR FROM d)::INT            AS year,
    EXTRACT(QUARTER FROM d)::INT         AS quarter,
    EXTRACT(MONTH FROM d)::INT           AS month,
    TO_CHAR(d, 'Mon')                    AS month_short,
    TO_CHAR(d, 'YYYY-MM')                AS year_month,
    EXTRACT(WEEK FROM d)::INT            AS iso_week,
    EXTRACT(ISODOW FROM d)::INT          AS day_of_week,
    TO_CHAR(d, 'Dy')                     AS day_name,
    (EXTRACT(ISODOW FROM d) IN (6, 7))   AS is_weekend
FROM generate_series('2016-09-01'::DATE, '2018-10-31'::DATE, INTERVAL '1 day') AS d;

ALTER TABLE mart.dim_date ADD PRIMARY KEY (date_key);

DROP TABLE IF EXISTS mart.dim_customer CASCADE;
CREATE TABLE mart.dim_customer AS
SELECT
    customer_id,
    customer_unique_id,
    LPAD(TRIM(customer_zip_code_prefix), 5, '0') AS zip_prefix,
    INITCAP(TRIM(customer_city))                 AS customer_city,
    UPPER(TRIM(customer_state))                  AS customer_state,
    CASE UPPER(TRIM(customer_state))
        WHEN 'SP' THEN 'Southeast' WHEN 'RJ' THEN 'Southeast'
        WHEN 'MG' THEN 'Southeast' WHEN 'ES' THEN 'Southeast'
        WHEN 'PR' THEN 'South'     WHEN 'SC' THEN 'South'     WHEN 'RS' THEN 'South'
        WHEN 'DF' THEN 'Central-West' WHEN 'GO' THEN 'Central-West'
        WHEN 'MT' THEN 'Central-West' WHEN 'MS' THEN 'Central-West'
        WHEN 'BA' THEN 'Northeast' WHEN 'PE' THEN 'Northeast' WHEN 'CE' THEN 'Northeast'
        WHEN 'MA' THEN 'Northeast' WHEN 'PB' THEN 'Northeast' WHEN 'RN' THEN 'Northeast'
        WHEN 'AL' THEN 'Northeast' WHEN 'SE' THEN 'Northeast' WHEN 'PI' THEN 'Northeast'
        ELSE 'North'
    END AS macro_region
FROM raw.customers;

ALTER TABLE mart.dim_customer ADD PRIMARY KEY (customer_id);

DROP TABLE IF EXISTS mart.dim_seller CASCADE;
CREATE TABLE mart.dim_seller AS
SELECT
    seller_id,
    LPAD(TRIM(seller_zip_code_prefix), 5, '0') AS zip_prefix,
    INITCAP(TRIM(seller_city))                 AS seller_city,
    UPPER(TRIM(seller_state))                  AS seller_state
FROM raw.sellers;

ALTER TABLE mart.dim_seller ADD PRIMARY KEY (seller_id);

DROP TABLE IF EXISTS mart.dim_product CASCADE;
CREATE TABLE mart.dim_product AS
SELECT
    p.product_id,
    COALESCE(NULLIF(TRIM(t.product_category_name_english), ''),
             NULLIF(TRIM(p.product_category_name), ''),
             'other_uncategorized') AS category_en,
    p.product_weight_g,
    p.product_photos_qty
FROM raw.products p
LEFT JOIN raw.category_translation t
    ON p.product_category_name = t.product_category_name;

ALTER TABLE mart.dim_product ADD PRIMARY KEY (product_id);

DROP TABLE IF EXISTS mart.fact_orders CASCADE;
CREATE TABLE mart.fact_orders AS
WITH item_agg AS (
    SELECT
        order_id,
        COUNT(*)                         AS item_count,
        SUM(price)                       AS items_gmv,
        SUM(freight_value)               AS total_freight,
        SUM(price + freight_value)       AS gross_order_value
    FROM raw.order_items
    GROUP BY order_id
),
pay_agg AS (
    SELECT
        order_id,
        SUM(payment_value)               AS total_paid,
        MAX(payment_installments)        AS max_installments,
        STRING_AGG(DISTINCT payment_type, ', ' ORDER BY payment_type) AS payment_types
    FROM raw.order_payments
    GROUP BY order_id
),
rev_agg AS (
    SELECT
        order_id,
        AVG(review_score)::NUMERIC(3, 2) AS avg_review_score,
        COUNT(*)                         AS review_count
    FROM raw.order_reviews
    GROUP BY order_id
)
SELECT
    o.order_id,
    o.customer_id,
    o.order_purchase_timestamp::DATE     AS order_date,
    o.order_purchase_timestamp,
    o.order_status,
    COALESCE(i.item_count, 0)            AS item_count,
    COALESCE(i.items_gmv, 0)             AS items_gmv,
    COALESCE(i.total_freight, 0)         AS total_freight,
    COALESCE(i.gross_order_value, 0)     AS gross_order_value,
    COALESCE(p.total_paid, 0)            AS total_paid,
    p.max_installments,
    p.payment_types,
    r.avg_review_score,
    CASE
        WHEN o.order_delivered_customer_date IS NOT NULL
        THEN EXTRACT(EPOCH FROM (o.order_delivered_customer_date - o.order_purchase_timestamp)) / 86400.0
    END AS delivery_days,
    CASE
        WHEN o.order_status = 'delivered'
         AND o.order_delivered_customer_date > o.order_estimated_delivery_date
        THEN 1 ELSE 0
    END AS is_late_delivery,
    CASE WHEN o.order_status IN ('canceled', 'unavailable') THEN 1 ELSE 0 END AS is_canceled
FROM raw.orders o
LEFT JOIN item_agg i ON o.order_id = i.order_id
LEFT JOIN pay_agg  p ON o.order_id = p.order_id
LEFT JOIN rev_agg  r ON o.order_id = r.order_id;

ALTER TABLE mart.fact_orders ADD PRIMARY KEY (order_id);
CREATE INDEX idx_fact_orders_date ON mart.fact_orders (order_date);
CREATE INDEX idx_fact_orders_customer ON mart.fact_orders (customer_id);

DROP TABLE IF EXISTS mart.fact_order_items CASCADE;
CREATE TABLE mart.fact_order_items AS
SELECT
    oi.order_id,
    oi.order_item_id,
    o.order_purchase_timestamp::DATE AS order_date,
    o.order_status,
    o.customer_id,
    oi.product_id,
    oi.seller_id,
    oi.price,
    oi.freight_value,
    (oi.price + oi.freight_value)    AS line_total
FROM raw.order_items oi
JOIN raw.orders o ON oi.order_id = o.order_id;

ALTER TABLE mart.fact_order_items ADD PRIMARY KEY (order_id, order_item_id);
CREATE INDEX idx_fact_items_date ON mart.fact_order_items (order_date);
CREATE INDEX idx_fact_items_product ON mart.fact_order_items (product_id);
CREATE INDEX idx_fact_items_seller ON mart.fact_order_items (seller_id);

DROP TABLE IF EXISTS mart.daily_kpi_summary CASCADE;
CREATE TABLE mart.daily_kpi_summary AS
SELECT
    order_date,
    COUNT(*)                                                                            AS total_orders,
    COUNT(*) FILTER (WHERE order_status = 'delivered')                                  AS delivered_orders,
    COALESCE(
        ROUND(SUM(gross_order_value) FILTER (WHERE order_status NOT IN ('canceled', 'unavailable')), 2),
        0
    )                                                                                   AS gmv,
    ROUND(
        AVG(gross_order_value) FILTER (WHERE order_status NOT IN ('canceled', 'unavailable')),
        2
    )                                                                                   AS aov,
    ROUND(100.0 * SUM(is_canceled) / NULLIF(COUNT(*), 0), 2)                            AS cancellation_rate_pct,
    ROUND(
        100.0 * SUM(is_late_delivery)
        / NULLIF(COUNT(*) FILTER (WHERE order_status = 'delivered'), 0), 2
    )                                                                                   AS late_delivery_rate_pct,
    ROUND(AVG(avg_review_score), 3)                                                     AS avg_review_score
FROM mart.fact_orders
WHERE order_date BETWEEN '2017-01-15' AND '2018-08-20'
GROUP BY order_date
ORDER BY order_date;

ALTER TABLE mart.daily_kpi_summary ADD PRIMARY KEY (order_date);
GRANT SELECT ON ALL TABLES IN SCHEMA mart TO rca_agent_ro;
