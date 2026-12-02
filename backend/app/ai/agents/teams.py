"""The agent catalogue: every specialist, its skills and the MCP tools it may call.

Insights (orchestrated by the insights supervisor graph)
  inventory_team : stock_analyst, demand_analyst
  audit_team     : stock_auditor
  purchasing_team: procurement_planner → cost_accountant (a small sub-graph)
  reporting_team : report_writer

Chat (orchestrated by the chat supervisor graph)
  chat_supervisor routes to one of: inventory / sales / purchasing / knowledge / general specialist.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.ai.agents.base import AgentSpec
from app.ai.outputs import (
    AnomalyOutput,
    BudgetOutput,
    ChatAnswer,
    DemandOutput,
    InsightsReport,
    ReorderOutput,
    StockPositionOutput,
)

# ---------------------------------------------------------------- insights specialists
STOCK_ANALYST = AgentSpec("inventory_team", "stock_analyst", "analyse_stock_position", StockPositionOutput,
                          skills=("stock_status_rules.md",), tools=("get_label_details",))
DEMAND_ANALYST = AgentSpec("inventory_team", "demand_analyst", "classify_demand", DemandOutput,
                           skills=("demand_classification.md",), tools=("get_label_details",))
STOCK_AUDITOR = AgentSpec("audit_team", "stock_auditor", "detect_anomalies", AnomalyOutput,
                          skills=("anomaly_checks.md",), tools=("get_label_details",))
PROCUREMENT_PLANNER = AgentSpec("purchasing_team", "procurement_planner", "recommend_reorders", ReorderOutput,
                                skills=("reorder_quantity_rules.md",), tools=("get_label_details",))
COST_ACCOUNTANT = AgentSpec("purchasing_team", "cost_accountant", "estimate_budget", BudgetOutput,
                            skills=("costing_rules.md",), tools=("calculate_purchase_cost",), max_iter=10)
REPORT_WRITER = AgentSpec("reporting_team", "report_writer", "write_insights_report", InsightsReport,
                          skills=("report_style_guide.md",))

# what each specialist asks the knowledge base (RAG) before it works
KNOWLEDGE_QUERIES = {
    "stock": "dead stock and slow stock advice, gold versus imitation jewellery stock value, clearance",
    "demand": "festivals seasons demand calendar {upcoming_season} wedding season monsoon",
    "audit": "common record mistakes sale entered twice cost typed wrongly sold below cost returns not recorded",
    "plan": "how much to reorder before festivals, imitation small frequent orders, purchase budget, dealers",
}

# ---------------------------------------------------------------- chat
Route = Literal["inventory", "sales", "purchasing", "knowledge", "general"]


class RouteDecision(BaseModel):
    route: Route = Field(description="Which specialist answers")
    reason: str = Field(default="", description="One short sentence")


CHAT_SUPERVISOR = AgentSpec("chat_team", "chat_supervisor", "route_question", RouteDecision)

_SNAPSHOT_SKILLS = ("answering_guidelines.md",)
CHAT_SPECIALISTS: dict[str, AgentSpec] = {
    "inventory": AgentSpec("chat_team", "inventory_specialist", "answer_question", ChatAnswer, _SNAPSHOT_SKILLS,
                           ("get_label_details", "search_designs", "get_stock_alerts", "get_demand_classification",
                            "get_period_stock"), max_iter=3),
    "sales": AgentSpec("chat_team", "sales_specialist", "answer_question", ChatAnswer, _SNAPSHOT_SKILLS,
                       ("get_sales_summary", "get_profitability", "compare_periods", "get_sales_breakdown",
                        "get_sales_trend"), max_iter=3),
    "purchasing": AgentSpec("chat_team", "purchasing_specialist", "answer_question", ChatAnswer, _SNAPSHOT_SKILLS,
                            ("get_reorder_baseline", "calculate_purchase_cost", "get_sales_breakdown",
                             "get_label_details"), max_iter=3),
    "knowledge": AgentSpec("chat_team", "knowledge_specialist", "answer_question", ChatAnswer, _SNAPSHOT_SKILLS,
                           ("search_knowledge",), max_iter=3),
    "general": AgentSpec("chat_team", "general_assistant", "answer_question", ChatAnswer, _SNAPSHOT_SKILLS),
}
AGENT_LABEL = {"inventory": "Inventory agent", "sales": "Sales agent", "purchasing": "Purchasing agent",
               "knowledge": "Knowledge agent", "general": "Accountant"}
