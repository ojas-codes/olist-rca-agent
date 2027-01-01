# Autonomous KPI Anomaly & Root-Cause Investigator (PostgreSQL + LangGraph + Power BI + Excel)

An end-to-end **Production Data Analytics & Agentic AI system** built on the Olist Brazilian E-Commerce dataset (9 relational tables, ~1.55M raw rows, 99,441 orders). Instead of stopping at "what dropped," this pipeline automatically detects statistical KPI anomalies, investigates **why** they happened via bounded read-only SQL tools, validates accuracy on a 25-case benchmark suite, and publishes results directly to an executive **Power BI Command Center** and a live-formula **Excel Ops Action Tracker**.

---

## Architecture Overview

```text
[9 Raw Olist CSVs]
        │ (PostgreSQL COPY)
        ▼
┌──────────────────────────────────────────────────────────┐
│ PostgreSQL Medallion Warehouse (olist_rca)               │
│  • raw.*   : 9 untouched source tables                   │
│  • mart.*  : Star Schema (zero join fan-out) + Daily KPI │
│  • agent.* : anomaly_events + rca_evidence_ledger        │
└──────────┬──────────────────────────────────▲────────────┘
           │ Phase 2 (Python / Pandas)        │ Phase 3 (Validated Pydantic JSON)
           ▼                                  │
  Deterministic Detector             Bounded LangGraph RCA Agent
  • Shifted 28d Median/MAD           • Dedicated read-only PG role (rca_agent_ro)
  • IQR + Materiality Guards         • Step 0 deterministic pipeline-health check
  • Weekday vs Weekend Split         • Hard 5-step tool cap + 100% SQL audit log
                                              │
                 ┌────────────────────────────┴────────────────────────────┐
                 ▼                                                         ▼
      Power BI Command Center                                  Automated Excel Workbook
      • 3-Page Star Schema + DAX                               • Live SUMIFS / Variance Formulas
      • Live AI Root-Cause Brief Card                          • HITL Dropdowns & Embedded Charts
      • Drill-Through SQL Evidence                             • Full SQL Governance Audit Tab
```

---

## Key Highlights
1. **Zero LLM Math:** All aggregations, rolling baselines, and anomaly scores run deterministically in PostgreSQL and Python.
2. **Defense-in-Depth DB Security:** Agent runs under read-only `rca_agent_ro` with `default_transaction_read_only=on`, 5-second timeouts, regex validation, and a 50-row cap.
3. **Pipeline-First Triage:** Step 0 checks hourly coverage, order volume, and missing line items before blaming business performance.
4. **25-Case Evaluation Harness:** Measures root-cause accuracy, synthetic pipeline-fault recall, false-alarm rejection, and numerical faithfulness.

---

## 2-Minute Interview Pitch

> *"In e-commerce analytics, dashboards tell you GMV dropped or late deliveries spiked—but analysts still spend hours slicing tables to find out why. I built an autonomous Root-Cause Analysis system on the 9-table Olist dataset in PostgreSQL. First, I modeled a Star Schema that pre-aggregates items, payments, and reviews to eliminate join fan-outs. Second, I built a deterministic anomaly detector using shifted 28-day Rolling Median/MAD and weekday-weekend baselines so Black Friday doesn't distort December alerts. When an anomaly triggers, a bounded 5-step LangGraph agent runs a pipeline-health check first, slices the database through a read-only PostgreSQL role, and writes a structured Evidence Ledger separating proven SQL drivers from unverified hypotheses. I benchmarked it on a 25-case test suite including injected pipeline faults, then connected everything to a 3-page Power BI Command Center and an automated Excel ops tracker with live variance formulas and human-in-the-loop sign-off."*

---

## Quick Start
See [`SETUP_GUIDE_BEGINNER.md`](SETUP_GUIDE_BEGINNER.md) for step-by-step setup and [`powerbi/POWERBI_SETUP_GUIDE.md`](powerbi/POWERBI_SETUP_GUIDE.md) for Power BI setup.

Run offline deterministic unit tests anytime with:
```bash
python -m unittest discover -s tests -v
```
