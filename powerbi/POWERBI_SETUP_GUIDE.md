# Phase 5B: Click-by-Click Power BI Desktop Build Guide (Zero Prior Knowledge)

Follow these exact clicks in **Power BI Desktop** (free from Microsoft Store on Windows).

---

## Step 1: Connect Power BI to Your Local PostgreSQL Database
1. Open **Power BI Desktop** -> click **Get data** (top left) -> **More...**
2. Search **PostgreSQL database** -> click **Connect**.
3. Fill in:
   - **Server:** `localhost:5432`
   - **Database:** `olist_rca`
   - **Data Connectivity mode:** `Import`
4. Click **OK** -> choose **Database** authentication -> enter Username `postgres` and your PostgreSQL password -> click **Connect**.
5. Check **exactly these 8 tables/views**:
   - `mart.dim_date`
   - `mart.dim_customer`
   - `mart.dim_product`
   - `mart.dim_seller`
   - `mart.fact_orders`
   - `mart.fact_order_items`
   - `agent.anomaly_events`
   - `agent.vw_rca_ledger_pbi`
6. Click **Load**.
   *(Note: Power BI imports PostgreSQL schema tables with a space, e.g., `mart fact_orders` and `agent vw_rca_ledger_pbi`. `powerbi/dax_measures.dax` already matches these exact default table names.)*

---

## Step 2: Wire Up the Star Schema (Model View)
Click the **Model view** icon (left sidebar). Verify these **One-to-Many (1 -> *)** single-direction relationships:

| From (1 Side — Dimension) | To (* Side — Fact / Agent) | Filter Direction |
|---|---|---|
| `mart.dim_date[date_key]` | `mart.fact_orders[order_date]` | Single |
| `mart.dim_date[date_key]` | `mart.fact_order_items[order_date]` | Single |
| `mart.dim_date[date_key]` | `agent.anomaly_events[order_date]` | Single |
| `mart.dim_date[date_key]` | `agent.vw_rca_ledger_pbi[order_date]` | Single |
| `mart.dim_customer[customer_id]` | `mart.fact_orders[customer_id]` | Single |
| `mart.dim_product[product_id]` | `mart.fact_order_items[product_id]` | Single |
| `mart.dim_seller[seller_id]` | `mart.fact_order_items[seller_id]` | Single |

Right-click `mart.dim_date` -> **Mark as date table** -> select `date_key`.

---

## Step 3: Paste Your DAX Measures
1. Home tab -> **Enter data** -> name the table `_Measures` -> click **Load**.
2. Right-click `_Measures` -> **New measure** -> copy-paste each measure from `powerbi/dax_measures.dax`.
3. Format currency measures (`Total GMV`, `AOV`, `GMV 28D Rolling Avg`) as Currency and rate measures (`Late Delivery Rate %`, `On-Time Delivery Rate %`, `Cancellation Rate %`, `GMV vs 28D Baseline %`, `Approval Rate %`, `Avg AI Confidence`) as Percentage.

---

## Step 4: Build the 3 Executive Dashboard Pages

### Page 1: `Executive Command Center`
* **Top Row (5 KPI Cards):** `Total GMV`, `AOV`, `Late Delivery Rate %`, `Avg Review Score`, `Adverse Anomalies`.
* **Top-Right Slicers:** `mart.dim_date[year_month]`, `mart.dim_customer[macro_region]`, `agent.vw_rca_ledger_pbi[severity]`.
* **Center-Left Line Chart:** X-axis = `mart.dim_date[date_key]`, Y-axis = `Total GMV` & `GMV 28D Rolling Avg`.
* **Bottom-Left Table (Flagged Anomalies):** `order_date`, `kpi_name`, `severity`, `z_score`, `root_cause_category`, `primary_driver_entity`, `review_status` (from `agent.vw_rca_ledger_pbi`).
* **Right Panel (AI Brief Cards):** Two Card visuals bound to `[Selected AI Brief]` and `[Selected Confirmed Drivers]`. Clicking any row in the anomaly table instantly updates the AI panel.

### Page 2: `RCA Drill-Through Evidence`
1. Create a new page named `RCA Drill-Through Evidence`.
2. In Visualizations -> drag `agent.vw_rca_ledger_pbi[order_date]` into **Add drill-through fields here**.
3. Add 4 visuals:
   - Card 1: `executive_summary` & `primary_driver_entity`
   - Card 2: `confirmed_drivers_text` (SQL-Verified Proof)
   - Card 3: `hypotheses_text` & `data_limitations_text`
   - Clustered Bar Chart: Y-axis = `mart.dim_customer[customer_state]`, X-axis = `Late Delivery Rate %` & `Total GMV`.

### Page 3: `AI Trust & Governance Scorecard`
* **Top Cards:** `Investigated Ledgers`, `Pending Human Approval`, `Approval Rate %`, `Avg AI Confidence`, `Avg Agent Steps`.
* **Donut Chart:** Legend = `review_status`, Values = `Investigated Ledgers`.
* **Column Chart:** X-axis = `root_cause_category`, Y-axis = `Investigated Ledgers`.
* **Table:** `order_date`, `kpi_name`, `pipeline_health_status`, `steps_taken`, `sql_query_count`, `confidence_score`, `model_used`.
* **Eval Benchmark Text Card:** Add your Phase 4 `eval/eval_report.md` accuracy numbers.

Save as `powerbi/olist_rca_command_center.pbix`.
