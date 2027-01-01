# Phase 3: Bounded 5-Step LangGraph Root-Cause Analysis Agent
import json
import os
import sys
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict
from dotenv import load_dotenv
from pydantic import BaseModel, Field, model_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv(PROJECT_ROOT / ".env")

try:
    from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
    from langchain_core.tools import tool
    from langchain_google_genai import ChatGoogleGenerativeAI
    from langgraph.graph import END, StateGraph
    from langgraph.graph.message import add_messages
    _LANGGRAPH_AVAILABLE = True
except ImportError:
    AIMessage = BaseMessage = HumanMessage = SystemMessage = ToolMessage = Any  # type: ignore[misc,assignment]
    ChatGoogleGenerativeAI = None  # type: ignore[assignment]
    END = StateGraph = None  # type: ignore[assignment]

    def add_messages(left, right):  # type: ignore[misc]
        return (left or []) + (right or [])

    def tool(fn):  # type: ignore[misc]
        return fn

    _LANGGRAPH_AVAILABLE = False

from src.agent import tools as rca_tools

MAX_INVESTIGATION_STEPS = 5

SCHEMA_CONTEXT = """
Available PostgreSQL Read-Only Tables (schema: mart):
- mart.fact_orders (order_id, customer_id, order_date, order_purchase_timestamp, order_status, item_count, items_gmv, total_freight, gross_order_value, total_paid, max_installments, payment_types, avg_review_score, delivery_days, is_late_delivery, is_canceled)
- mart.fact_order_items (order_id, order_item_id, order_date, order_status, customer_id, product_id, seller_id, price, freight_value, line_total)
- mart.dim_customer (customer_id, customer_unique_id, zip_prefix, customer_city, customer_state, macro_region)
- mart.dim_product (product_id, category_en, product_weight_g, product_photos_qty)
- mart.dim_seller (seller_id, zip_prefix, seller_city, seller_state)
- mart.daily_kpi_summary (order_date, total_orders, delivered_orders, gmv, aov, cancellation_rate_pct, late_delivery_rate_pct, avg_review_score)
"""


class ConfirmedDriver(BaseModel):
    finding: str = Field(description="Concrete, quantified finding proven directly by SQL results.")
    metric_evidence: str = Field(description="Exact numbers copied from SQL output (target vs 28d baseline).")
    supporting_slice: str = Field(description="Dimension and segment, e.g., customer_state=RJ or category_en=watches_gifts.")


class HypothesisItem(BaseModel):
    hypothesis: str = Field(description="Plausible business or operational explanation not directly observable in SQL.")
    why_unconfirmed: str = Field(description="Missing data preventing confirmation (e.g., promo calendar, carrier strike logs).")
    validation_needed: str = Field(description="Specific data source or team check required to verify.")


class EvidenceLedger(BaseModel):
    root_cause_category: Literal[
        "DATA_PIPELINE_ISSUE",
        "LOGISTICS_DELIVERY",
        "DEMAND_SURGE",
        "SELLER_OR_CATEGORY_SHIFT",
        "CANCELLATION_SPIKE",
        "MIXED_OR_INCONCLUSIVE",
    ]
    pipeline_health_status: Literal["HEALTHY", "SUSPECT_PARTIAL_LOAD", "MISSING_DATA"]
    confidence_score: float = Field(description="Analytical confidence from 0.0 to 1.0.")
    executive_summary: str = Field(description="2-3 sentence executive brief citing exact observed numbers.")
    primary_driver_entity: str = Field(description="Short label for Power BI card, e.g., 'State: RJ' or 'Black Friday Surge'.")
    confirmed_drivers: list[ConfirmedDriver] = Field(description="1 to 5 SQL-proven drivers.")
    hypotheses: list[HypothesisItem] = Field(description="1 to 4 unconfirmed external hypotheses.")
    data_limitations: list[str] = Field(description="1 to 4 dataset limitations.")
    next_tests: list[str] = Field(description="1 to 4 recommended follow-up checks.")

    @model_validator(mode="after")
    def _normalize_bounds(self) -> "EvidenceLedger":
        self.confidence_score = round(max(0.0, min(1.0, float(self.confidence_score))), 2)
        self.confirmed_drivers = list(self.confirmed_drivers or [])[:5]
        if not self.confirmed_drivers:
            self.confirmed_drivers = [
                ConfirmedDriver(
                    finding="No concentrated single-segment driver exceeded baseline variance thresholds.",
                    metric_evidence="Observed variance distributed across segments.",
                    supporting_slice="overall",
                )
            ]
        self.hypotheses = list(self.hypotheses or [])[:4]
        if not self.hypotheses:
            self.hypotheses = [
                HypothesisItem(
                    hypothesis="External commercial, promotional, or carrier network variation.",
                    why_unconfirmed="Olist public schema lacks marketing promo logs and carrier scan events.",
                    validation_needed="Cross-check commercial promo calendar and logistics SLA logs.",
                )
            ]
        self.data_limitations = [s for s in (self.data_limitations or []) if str(s).strip()][:4] or [
            "Olist dataset lacks promotional calendars, ad spend, site traffic, and carrier-level scan events."
        ]
        self.next_tests = [s for s in (self.next_tests or []) if str(s).strip()][:4] or [
            "Review segment-level order logs with operations and fulfillment owners."
        ]
        return self


def enforce_deterministic_ledger_rules(ledger_dict: dict, integrity_report: dict) -> dict:
    """Guarantees Step 0 pipeline health status and pipeline fault classification cannot be overridden by LLM drift."""
    out = dict(ledger_dict)
    actual_health = (integrity_report or {}).get("pipeline_health_status", "HEALTHY")
    out["pipeline_health_status"] = actual_health
    if actual_health != "HEALTHY":
        out["root_cause_category"] = "DATA_PIPELINE_ISSUE"
    return out


def _extract_message_text(msg: Any) -> str:
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        return "\n".join(p.strip() for p in parts if p and p.strip())
    return ""


@tool
def slice_kpi_by_dimension_tool(order_date: str, dimension: str, top_n: int = 10, focus_kpi: str = "") -> str:
    """
    Slice KPIs on order_date vs prior 28-day daily baseline across one dimension.
    Valid dimensions: customer_state, macro_region, payment_types, category_en, seller_id, seller_state.
    Optional focus_kpi: gmv, aov, late_delivery_rate_pct, cancellation_rate_pct, avg_review_score.
    """
    res = rca_tools.slice_kpi_by_dimension(
        order_date=order_date,
        dimension=dimension,
        top_n=top_n,
        focus_kpi=focus_kpi or "gmv",
    )
    return json.dumps(res, default=str)


@tool
def query_postgres_readonly_tool(sql_query: str) -> str:
    """
    Run a targeted read-only SELECT/WITH SQL query on mart tables (max 50 rows, 5s timeout).
    """
    res = rca_tools.run_safe_readonly_sql(sql_query)
    return json.dumps(res, default=str)


TOOLS = [slice_kpi_by_dimension_tool, query_postgres_readonly_tool]
TOOL_MAP = {getattr(t, "name", getattr(t, "__name__", "")): t for t in TOOLS}


class RCAState(TypedDict):
    anomaly: dict
    integrity_report: dict
    messages: Annotated[list[BaseMessage], add_messages]
    sql_audit_log: list[dict]
    step_count: int
    ledger: dict | None


def get_llm():
    if not _LANGGRAPH_AVAILABLE or ChatGoogleGenerativeAI is None:
        raise ModuleNotFoundError("LangGraph / LangChain dependencies are missing. Run: pip install -r requirements.txt")
    api_key = (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key or api_key == "your_gemini_api_key_here":
        raise RuntimeError(
            "GOOGLE_API_KEY is not configured. Copy .env.example to .env and paste your Gemini API key "
            "from https://aistudio.google.com/apikey"
        )
    return ChatGoogleGenerativeAI(
        model=os.getenv("LLM_MODEL", "gemini-2.5-flash"),
        google_api_key=api_key,
        temperature=0,
        max_retries=3,
    )


def integrity_check_node(state: RCAState) -> dict:
    order_date = str(state["anomaly"]["order_date"])
    report = rca_tools.run_deterministic_integrity_check(order_date)

    audit_entry = {
        "step": 0,
        "tool": "deterministic_integrity_check",
        "sql": report["executed_sql"],
        "row_count": 1,
        "result_preview": report["metrics"],
    }

    system_prompt = f"""You are a Senior Data Analyst conducting a Root-Cause Analysis (RCA) on an e-commerce KPI anomaly.
{SCHEMA_CONTEXT}

Strict analytical rules:
1. NEVER invent, estimate, or compute numbers in your head—cite ONLY values returned by your SQL tools.
2. Check the deterministic pipeline integrity report first. If pipeline_health_status is NOT HEALTHY, classify root_cause_category as DATA_PIPELINE_ISSUE.
3. If the anomaly z_score magnitude is below 2.5 and slices show no concentrated driver, classify as MIXED_OR_INCONCLUSIVE with low confidence (<=0.45). Do NOT invent a crisis on normal noise days.
4. Use slice_kpi_by_dimension_tool first (customer_state, category_en, seller_id, payment_types), then optional targeted read-only SQL checks.
5. Hard budget: {MAX_INVESTIGATION_STEPS} tool steps max. Stop once you have clear quantified proof.
"""

    user_prompt = f"""Investigate this flagged KPI anomaly:
Anomaly Metadata:
{json.dumps(state['anomaly'], indent=2, default=str)}

Step 0 — Deterministic Pipeline Integrity Report:
{json.dumps({k: v for k, v in report.items() if k != 'executed_sql'}, indent=2, default=str)}

Begin slicing the data to isolate the root cause."""

    return {
        "integrity_report": report,
        "sql_audit_log": [audit_entry],
        "step_count": 0,
        "messages": [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt),
        ],
    }


def investigator_node(state: RCAState) -> dict:
    llm_with_tools = get_llm().bind_tools(TOOLS)
    response = llm_with_tools.invoke(state["messages"])
    return {"messages": [response]}


def execute_tools_node(state: RCAState) -> dict:
    last_msg = state["messages"][-1]
    new_step = state["step_count"] + 1
    tool_messages = []
    updated_audit = list(state["sql_audit_log"])
    anomaly_kpi = str(state["anomaly"].get("kpi_name", "gmv"))

    for call in last_msg.tool_calls:
        tool_name = call["name"]
        tool_args = dict(call["args"] or {})
        tool_fn = TOOL_MAP.get(tool_name)

        if tool_name == "slice_kpi_by_dimension_tool" and not tool_args.get("focus_kpi"):
            tool_args["focus_kpi"] = anomaly_kpi

        if not tool_fn:
            raw_output = json.dumps({"error": f"Unknown tool: {tool_name}"})
            parsed = {"error": f"Unknown tool: {tool_name}"}
        else:
            raw_output = tool_fn.invoke(tool_args)
            try:
                parsed = json.loads(raw_output)
            except json.JSONDecodeError:
                parsed = {"raw": raw_output}

        if "executed_sql" in parsed:
            rows = parsed.get("rows", [])
            updated_audit.append(
                {
                    "step": new_step,
                    "tool": tool_name,
                    "args": tool_args,
                    "sql": parsed["executed_sql"],
                    "row_count": len(rows),
                    "rows": rows[:50],
                    "top_rows": rows[:10],
                    "error": parsed.get("error"),
                }
            )

        llm_view = {k: v for k, v in parsed.items() if k != "executed_sql"}
        tool_messages.append(
            ToolMessage(content=json.dumps(llm_view, default=str), tool_call_id=call["id"])
        )

    return {
        "messages": tool_messages,
        "sql_audit_log": updated_audit,
        "step_count": new_step,
    }


def route_after_investigator(state: RCAState) -> Literal["execute_tools", "synthesize_ledger"]:
    last_msg = state["messages"][-1]
    has_calls = isinstance(last_msg, AIMessage) and bool(last_msg.tool_calls)
    if has_calls and state["step_count"] < MAX_INVESTIGATION_STEPS:
        return "execute_tools"
    return "synthesize_ledger"


def synthesize_ledger_node(state: RCAState) -> dict:
    structured_llm = get_llm().with_structured_output(EvidenceLedger)
    evidence_bundle = [
        {
            "step": entry["step"],
            "tool": entry["tool"],
            "args": entry.get("args"),
            "result_preview": (
                entry["result_preview"]
                if "result_preview" in entry
                else entry.get("rows", entry.get("top_rows"))
            ),
            "error": entry.get("error"),
        }
        for entry in state["sql_audit_log"]
    ]

    investigator_notes = ""
    if state.get("messages"):
        last_msg = state["messages"][-1]
        if isinstance(last_msg, AIMessage) and not getattr(last_msg, "tool_calls", None):
            investigator_notes = _extract_message_text(last_msg)

    notes_block = (
        f"\nInvestigator Preliminary Notes (verify every number against SQL Results below):\n{investigator_notes}\n"
        if investigator_notes
        else ""
    )

    synth_prompt = f"""Produce the final structured EvidenceLedger JSON for this anomaly investigation.

CRITICAL GROUNDING RULES:
1. Every number in executive_summary and confirmed_drivers MUST appear verbatim in the Anomaly Metadata, Pipeline Integrity Report, or Verified SQL Results below. Do NOT do mental arithmetic or invent percentages.
2. Put external/unverified explanations (promotions, holidays, carrier strikes) strictly inside hypotheses—never inside confirmed_drivers.
3. Explicitly list data_limitations (Olist lacks promo calendars, ad spend, website traffic, and carrier-level tracking).
4. Set pipeline_health_status to '{state["integrity_report"]["pipeline_health_status"]}'. If pipeline_health_status != 'HEALTHY', root_cause_category MUST be 'DATA_PIPELINE_ISSUE'.

Anomaly Metadata:
{json.dumps(state['anomaly'], indent=2, default=str)}

Pipeline Integrity Report:
{json.dumps({k: v for k, v in state['integrity_report'].items() if k != 'executed_sql'}, indent=2, default=str)}
{notes_block}
Verified SQL Results Collected Across Investigation:
{json.dumps(evidence_bundle, indent=2, default=str)}
"""
    ledger_obj: EvidenceLedger = structured_llm.invoke([HumanMessage(content=synth_prompt)])
    if ledger_obj is None:
        raise RuntimeError("Structured LLM synthesis returned empty output.")
    enforced = enforce_deterministic_ledger_rules(ledger_obj.model_dump(), state["integrity_report"])
    return {"ledger": enforced}


def build_rca_graph():
    if not _LANGGRAPH_AVAILABLE or StateGraph is None:
        raise ModuleNotFoundError("LangGraph / LangChain dependencies are missing. Run: pip install -r requirements.txt")
    builder = StateGraph(RCAState)
    builder.add_node("integrity_check", integrity_check_node)
    builder.add_node("investigator", investigator_node)
    builder.add_node("execute_tools", execute_tools_node)
    builder.add_node("synthesize_ledger", synthesize_ledger_node)

    builder.set_entry_point("integrity_check")
    builder.add_edge("integrity_check", "investigator")
    builder.add_conditional_edges(
        "investigator",
        route_after_investigator,
        {"execute_tools": "execute_tools", "synthesize_ledger": "synthesize_ledger"},
    )
    builder.add_edge("execute_tools", "investigator")
    builder.add_edge("synthesize_ledger", END)
    return builder.compile()
