# Sample Eval Report Preview
Run `python -m src.eval_harness --limit 25` after Phase 3 to generate your live `eval/eval_report.md`.

What the automated 25-case benchmark measures:
- **10 Real Historical Anomalies** (Black Friday 2017 GMV surge, Feb-Mar 2018 delivery spikes, review drops)
- **5 Synthetic Data Pipeline Faults** (missing hours, zero-row outage, missing order_items joins)
- **5 Synthetic Operational Faults** (isolated state/category/seller spikes)
- **5 Normal Noise Control Days** (verifies the agent does not hallucinate crises)
