# Zero-to-Hero Setup Guide (Step-by-Step From Scratch)

Follow these steps in order. You do **not** need to write any code—every script is already built for you.

---

## Step 1: Install the 4 Free Tools (15 minutes)
1. **PostgreSQL 16** (includes pgAdmin): https://www.postgresql.org/download/  
   *Remember the password you choose for user `postgres`. Keep default port `5432`.*
2. **Python 3.11+** (3.11 through 3.14 supported): https://www.python.org/downloads/  
   *On Windows, tick **"Add python.exe to PATH"** before clicking Install.*
3. **VS Code** (optional): https://code.visualstudio.com/
4. **Power BI Desktop** (Windows): Free from the **Microsoft Store**.

---

## Step 2: Get Your Free Gemini API Key (2 minutes)
1. Visit https://aistudio.google.com/apikey and sign in with Google.
2. Click **Create API key** and copy it.

---

## Step 3: Download the Kaggle Olist Dataset (3 minutes)
1. Visit https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce and click **Download**.
2. Unzip it and place all **9 `.csv` files** inside `olist-rca-agent/data/raw/`.

---

## Step 4: Set Up Python & `.env`
Open PowerShell / Terminal inside `olist-rca-agent/` and run:

```bash
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```
*(On macOS/Linux activate with `source .venv/bin/activate`.)*

Copy `.env.example` to `.env`, open `.env`, and paste your `PG_PASSWORD` and `GOOGLE_API_KEY`.

---

## Step 5: Run All 5 Phases With Simple Commands

### Phase 1 — Build Database, Load 1.55M Rows & Star Schema
```bash
python -m src.setup_database
```
*Expected:* `Verified mart.fact_orders -> 99,441 total | 96,478 delivered | ~8.11% late delivery`.

### Phase 2 — Run Deterministic Anomaly Detector
```bash
python -m src.detect_anomalies
```

### Phase 3 — Run Bounded AI Root-Cause Investigator & Human Sign-Off
```bash
python -m src.run_rca_agent --top-n 5
python -m src.run_rca_agent --top-n 3 --include-favorable
python -m src.review_ledgers_cli
```

### Phase 4 — Run 25-Case Proof-of-Accuracy Benchmark
```bash
python -m src.eval_harness --limit 5
python -m src.eval_harness --limit 25
```
Open `eval/eval_report.md` for your resume-ready accuracy scorecard.

### Phase 5A — Export Live-Formula Executive Excel Workbook
```bash
python -m src.export_excel_tracker
# Or generate a demo workbook without PostgreSQL:
python -m src.export_excel_tracker --demo
```
Open the generated `.xlsx` inside `exports/`.

### Phase 5B — Build Power BI Command Center
Follow `powerbi/POWERBI_SETUP_GUIDE.md` click-by-click.
