"""The agent catalogue: every agent, its skills, the MCP tools it may call and its output model.

Insights (hub: the insights supervisor graph, app/ai/graphs/insights)
  inventory_team : stock_analyst, demand_analyst
  audit_team     : stock_auditor
  purchasing_team: procurement_planner -> cost_accountant (a sub-graph)
  reporting_team : report_writer

Chat (hub: the chat supervisor agent, app/ai/graphs/chat)
  chat_supervisor calls the inventory / sales / purchasing / knowledge specialists as tools.
"""
from __future__ import annotations

from typing import Literal

from app.ai.agents.factory import AgentSpec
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
                          skills=("stock-status-rules",), tools=("get_label_details",))
DEMAND_ANALYST = AgentSpec("inventory_team", "demand_analyst", "classify_demand", DemandOutput,
                           skills=("demand-classification",), tools=("get_label_details",))
STOCK_AUDITOR = AgentSpec("audit_team", "stock_auditor", "detect_anomalies", AnomalyOutput,
                          skills=("anomaly-checks",), tools=("get_label_details",))
PROCUREMENT_PLANNER = AgentSpec("purchasing_team", "procurement_planner", "recommend_reorders", ReorderOutput,
                                skills=("reorder-quantity-rules",), tools=("get_label_details",))
COST_ACCOUNTANT = AgentSpec("purchasing_team", "cost_accountant", "estimate_budget", BudgetOutput,
                            skills=("costing-rules",), tools=("calculate_purchase_cost",), max_iter=10)
REPORT_WRITER = AgentSpec("reporting_team", "report_writer", "write_insights_report", InsightsReport,
                          skills=("report-style-guide",))

# what each insights specialist asks the knowledge base (RAG) before it works
KNOWLEDGE_QUERIES = {
    "stock": "dead stock and slow stock advice, gold versus imitation jewellery stock value, clearance",
    "demand": "festivals seasons demand calendar {upcoming_season} wedding season monsoon",
    "audit": "common record mistakes sale entered twice cost typed wrongly sold below cost returns not recorded",
    "plan": "how much to reorder before festivals, imitation small frequent orders, purchase budget, dealers",
}

# ---------------------------------------------------------------- chat
Specialist = Literal["inventory", "sales", "purchasing", "knowledge"]
_CHAT_SKILLS = ("answering-guidelines",)

CHAT_SUPERVISOR = AgentSpec("chat_team", "chat_supervisor", "coordinate_answer", ChatAnswer, _CHAT_SKILLS,
                            max_iter=4)
CHAT_SPECIALISTS: dict[str, AgentSpec] = {
    "inventory": AgentSpec("chat_team", "inventory_specialist", "answer_question", ChatAnswer, _CHAT_SKILLS,
                           ("get_label_details", "search_designs", "get_stock_alerts", "get_demand_classification",
                            "get_period_stock"), max_iter=3),
    "sales": AgentSpec("chat_team", "sales_specialist", "answer_question", ChatAnswer, _CHAT_SKILLS,
                       ("get_sales_summary", "get_profitability", "compare_periods", "get_sales_breakdown",
                        "get_sales_trend"), max_iter=3),
    "purchasing": AgentSpec("chat_team", "purchasing_specialist", "answer_question", ChatAnswer, _CHAT_SKILLS,
                            ("get_reorder_baseline", "calculate_purchase_cost", "get_sales_breakdown",
                             "get_label_details"), max_iter=3),
    "knowledge": AgentSpec("chat_team", "knowledge_specialist", "answer_question", ChatAnswer, _CHAT_SKILLS,
                           ("search_knowledge",), max_iter=3),
}
AGENT_LABEL = {"inventory": "Inventory agent", "sales": "Sales agent", "purchasing": "Purchasing agent",
               "knowledge": "Knowledge agent", "supervisor": "Accountant"}

ALL_SPECS = [STOCK_ANALYST, DEMAND_ANALYST, STOCK_AUDITOR, PROCUREMENT_PLANNER, COST_ACCOUNTANT, REPORT_WRITER,
             CHAT_SUPERVISOR, *CHAT_SPECIALISTS.values()]
