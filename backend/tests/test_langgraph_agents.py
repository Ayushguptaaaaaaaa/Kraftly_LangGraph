"""Drive the real LangGraph code paths with a scripted fake chat model (no API key, no network).

The fake model plays every agent: it recognises the agent from its system prompt, calls MCP tools the first
time (ReAct), then returns the JSON the agent must produce. This exercises the supervisor fan-out, the
specialists' tool loops through the in-process MCP server, the purchasing sub-graph, chat routing and RAG.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class ScriptedChat(BaseChatModel):
    log: list = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):  # ReAct agents bind tools; the script decides when to call them
        return self

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        system = str(messages[0].content)
        human = " ".join(str(m.content) for m in messages[1:2])
        tool_results = [m for m in messages if isinstance(m, ToolMessage)]
        labels = re.findall(r'"label":"([A-Z]{1,5}-\d+)"', human)
        self.log.append({"agent": system[:60], "tools_seen": [t.name for t in tool_results],
                         "tool_text": " ".join(str(t.content) for t in tool_results)[:300]})

        def call(name, args):
            return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{len(self.log)}"}])

        def final(obj):
            return AIMessage(content=json.dumps(obj))

        if "Inventory Analyst" in system:
            msg = call("get_label_details", {"label": labels[0]}) if not tool_results and labels else final({
                "summary": "Scripted stock summary.", "out_of_stock": [], "low_stock": [], "dead_stock": [],
                "category_notes": []})
        elif "Demand and Trend Analyst" in system:
            msg = final({"summary": "Scripted demand summary.", "high_demand": [], "low_demand": [],
                         "seasonal_notes": ["Wedding season ahead."], "trend_notes": []})
        elif "Stock Auditor" in system:
            msg = final({"summary": "Scripted audit.", "items": []})
        elif "Purchase Planner" in system:
            msg = final({"summary": "Scripted plan.", "items": [
                {"label": lb, "suggested_qty": 2, "priority": "HIGH", "reason": "Sold out best seller."}
                for lb in labels[:3]], "skipped": []})
        elif "Cost Accountant" in system:
            msg = call("calculate_purchase_cost", {"label": labels[0], "quantity": 2}) if not tool_results else final(
                {"items": [], "total_budget": 0, "by_category": [], "notes": "Scripted cost note."})
        elif "Chief Accountant" in system:
            msg = final({"headline": "Scripted headline from the report writer", "conclusion": "Scripted.",
                         "confidence": "MEDIUM", "key_numbers": [], "recommended_actions": [],
                         "whats_selling": "", "whats_not_selling": "", "money_view": "", "customers_view": "",
                         "risks": "", "data_quality_notes": []})
        elif "routes each of" in system:
            msg = final({"route": "general", "reason": "small talk"})
        elif "Knowledge Specialist" in system:
            msg = final({"answer_markdown": "HUID is a 6-digit hallmark code [1].", "follow_up_questions": []})
        else:  # chat specialists
            msg = final({"answer_markdown": f"Scripted answer by {system.split(' for ')[0][12:]}",
                         "follow_up_questions": ["Anything else?"]})
        return ChatResult(generations=[ChatGeneration(message=msg)])


@pytest.fixture()
def scripted():
    from app.ai.llm import model_manager

    fake = ScriptedChat()
    fake.log = []
    model_manager.set_test_llm(fake)
    yield fake
    model_manager.set_test_llm(None)


def _wait(api, job_id, timeout=60):
    for _ in range(timeout * 4):
        j = api.get(f"/jobs/{job_id}").json()
        if j["status"] in ("SUCCEEDED", "FAILED"):
            return j
        time.sleep(0.25)
    raise AssertionError("job did not finish")


def test_insights_supervisor_runs_specialists_with_mcp_tools(api, scripted):
    api.post("/admin/demo-data", {})
    run = api.post("/insights/runs", {}).json()
    job = _wait(api, run["job_id"])
    assert job["status"] == "SUCCEEDED" and [s["status"] for s in job["steps"]] == ["DONE"] * 7
    latest = api.get("/insights/latest").json()
    assert latest["status"] == "COMPLETE" and latest["models_used"] == ["test-model"]
    assert latest["report"]["headline"] == "Scripted headline from the report writer"
    assert latest["stock_position"]["summary"] == "Scripted stock summary."
    plan = api.get(f"/purchase-plans/{latest['purchase_plan']['id']}").json()
    assert plan["source"] == "AI" and plan["items"]
    agents = " ".join(e["agent"] for e in scripted.log)
    for who in ("Inventory Analyst", "Demand and Trend Analyst", "Stock Auditor", "Purchase Planner",
                "Cost Accountant", "Chief Accountant"):
        assert who in agents, who
    # the ReAct agents really called MCP tools and got exact data back
    seen = [e for e in scripted.log if e["tools_seen"]]
    assert any("get_label_details" in e["tools_seen"] and "current_stock" in e["tool_text"] for e in seen)
    assert any("calculate_purchase_cost" in e["tools_seen"] and "line_total" in e["tool_text"] for e in seen)


def test_chat_supervisor_routes_to_specialists(api, scripted):
    api.post("/admin/demo-data", {})
    sid = api.post("/chat/sessions", {}).json()["id"]

    def ask(text):
        api.post(f"/chat/sessions/{sid}/messages", {"text": text})
        for _ in range(200):
            last = api.get(f"/chat/sessions/{sid}").json()["messages"][-1]
            if last["status"] != "PENDING":
                return last
            time.sleep(0.1)
        raise AssertionError("no answer")

    k = ask("What is HUID on gold jewellery?")           # rules → knowledge agent with RAG + cited sources
    assert "Knowledge agent" in k["payload"]["model_used"] and "gst_billing_and_compliance.md" in k["content"]
    s = ask("Why did profit drop compared with last month?")   # rules → sales agent
    assert "Sales agent" in s["payload"]["model_used"]
    g = ask("Hello there, good morning")                  # no keyword → LLM router → general assistant
    assert g["payload"]["model_used"].endswith("Accountant")
    i = ask("How is ER-1005 doing?")                      # a label → inventory agent
    assert "Inventory agent" in i["payload"]["model_used"]


def test_mcp_http_endpoint_requires_token_and_lists_tools(client, owner):
    hdr = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    assert client.post("/mcp", json=body, headers=hdr).status_code == 401
    r = client.post("/mcp", json=body, headers={**hdr, **owner})
    assert r.status_code == 200, r.text
    names = [t["name"] for t in r.json()["result"]["tools"]]
    assert "get_label_details" in names and "search_knowledge" in names and len(names) == 15
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "search_knowledge", "arguments": {"query": "GST on imitation jewellery", "k": 2}}}
    res = client.post("/mcp", json=call, headers={**hdr, **owner}).json()["result"]
    payload = json.loads(res["content"][0]["text"])
    assert payload["results"][0]["source"] == "gst_billing_and_compliance.md"


def test_rag_hybrid_retrieval_and_report_memory(api):
    from app.rag.knowledge import get_kb

    kb = get_kb()
    kb.build_vector_index()
    assert kb.status()["vector_index"] is True
    top = kb.search("When do families avoid buying jewellery?", k=3)
    assert any(h.source == "seasons_and_festivals.md" for h in top) and all(h.matched for h in top)
    assert kb.search("how do I cancel a bill", k=1)[0].source == "kraftly_user_guide.md"
    # a finished insights report becomes retrievable memory
    api.post("/admin/demo-data", {})
    run = api.post("/insights/runs", {}).json()
    _wait(api, run["job_id"])
    mem = kb.search("insights report headline sold out", k=3, kinds=["report"])
    assert mem and mem[0].kind == "report"
