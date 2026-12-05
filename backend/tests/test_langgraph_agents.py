"""Drive the real agent code paths with a scripted fake chat model (no API key, no network).

The fake model plays every agent: it recognises the agent from its system prompt, calls tools the way a real
model would (MCP data tools, or the chat specialists as tools), and finishes with a structured-output tool call
named after the agent's Pydantic output model (LangChain ToolStrategy). This exercises the insights hub and its
workers, the specialists' tool loops through the in-process MCP server, the purchasing sub-graph, the chat
supervisor calling specialists, and RAG.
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

LABEL_RE = re.compile(r"\b[A-Za-z]{1,5}-\d{2,}\b")
ROUTES = [  # what a sensible supervisor model would do with these questions
    ("knowledge", ("gst", "hallmark", "huid", "kundan", "festival", "how do i")),
    ("purchasing", ("restock", "reorder", "dealer", "budget")),
    ("sales", ("profit", "revenue", "sales", "customer", "compare")),
    ("inventory", ("stock", "sold out", "dead", "design")),
]


def _tool_name(t) -> str:
    if isinstance(t, dict):
        return t.get("name") or t.get("function", {}).get("name", "")
    return getattr(t, "name", "") or getattr(t, "__name__", "")


class ScriptedChat(BaseChatModel):
    log: list = []
    bound: list[str] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):  # remember what this agent may call
        return self.model_copy(update={"bound": [_tool_name(t) for t in tools]})

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        system = str(messages[0].content)
        human = " ".join(str(m.content) for m in messages[1:2])
        tool_results = [m for m in messages if isinstance(m, ToolMessage)]
        labels = re.findall(r'"label":"([A-Z]{1,5}-\d+)"', human)
        self.log.append({"agent": system[:60], "tools_seen": [t.name for t in tool_results],
                         "tool_text": " ".join(str(t.content) for t in tool_results)[:300], "bound": self.bound})

        def call(*calls):
            return AIMessage(content="", tool_calls=[{"name": n, "args": a, "id": f"call_{len(self.log)}_{i}"}
                                                    for i, (n, a) in enumerate(calls)])

        def final(obj):  # ToolStrategy: the answer is a call to the tool named after the output model
            schema = next(n for n in self.bound if n[:1].isupper())
            return call((schema, obj))

        if "Inventory Analyst" in system:
            msg = call(("get_label_details", {"label": labels[0]})) if not tool_results and labels else final({
                "summary": "Scripted stock summary.", "out_of_stock": [], "low_stock": [], "dead_stock": [],
                "category_notes": []})
        elif "Demand and Trend Analyst" in system:
            assert labels, "the demand analyst must receive the facts pack"
            msg = final({"summary": "Scripted demand summary.", "high_demand": [], "low_demand": [],
                         "seasonal_notes": ["Wedding season ahead."], "trend_notes": []})
        elif "Stock Auditor" in system:
            msg = final({"summary": "Scripted audit.", "items": []})
        elif "Purchase Planner" in system:
            msg = final({"summary": "Scripted plan.", "items": [
                {"label": lb, "suggested_qty": 2, "priority": "HIGH", "reason": "Sold out best seller."}
                for lb in labels[:3]], "skipped": []})
        elif "Cost Accountant" in system:
            msg = call(("calculate_purchase_cost", {"label": labels[0], "quantity": 2})) if not tool_results else \
                final({"items": [], "total_budget": 0, "by_category": [], "notes": "Scripted cost note."})
        elif "Chief Accountant" in system:
            msg = final({"headline": "Scripted headline from the report writer", "conclusion": "Scripted.",
                         "confidence": "MEDIUM", "key_numbers": [], "recommended_actions": [],
                         "whats_selling": "", "whats_not_selling": "", "money_view": "", "customers_view": "",
                         "risks": "", "data_quality_notes": []})
        elif "Head Accountant" in system:  # the chat supervisor
            question = re.search(r"<question>(.*?)</question>", human, re.S).group(1).strip()
            if tool_results:
                replies = [json.loads(str(t.content))["answer_markdown"] for t in tool_results]
                msg = final({"answer_markdown": "Supervisor: " + " / ".join(replies), "follow_up_questions": []})
            else:
                q = f" {question.lower()} "
                routes = ["inventory"] if LABEL_RE.search(question) else [
                    r for r, words in ROUTES if any(w in q for w in words)]
                msg = call(*[(f"ask_{r}_agent", {"request": question}) for r in routes]) if routes else final(
                    {"answer_markdown": "Good morning! How can I help with the shop today?",
                     "follow_up_questions": []})
        elif "Personal Accountant" in system:   # the default chat agent
            question = re.search(r"<question>(.*?)</question>", human, re.S).group(1).strip()
            lab = LABEL_RE.search(question)
            if not tool_results and lab:
                msg = call(("get_label_details", {"label": lab.group(0)}))
            elif not tool_results and "least" in question.lower():
                msg = call(("rank_designs_by_sales", {"order": "lowest"}))
            else:
                msg = final({"answer_markdown": "Accountant: " + (str(tool_results[0].content)[:200] if tool_results
                                                                  else "answered from the snapshot"),
                             "follow_up_questions": []})
        elif "Knowledge Specialist" in system:
            msg = final({"answer_markdown": "HUID is a 6-digit hallmark code [1].", "follow_up_questions": []})
        else:  # the other chat specialists
            msg = final({"answer_markdown": f"Scripted answer by {system.split(' (AI')[0][12:]}",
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
    # every agent answered through its typed output tool (structured output)
    assert all(any(n[:1].isupper() for n in e["bound"]) for e in scripted.log)


def test_chat_supervisor_calls_specialists_as_tools(api, scripted, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "CHAT_AGENT_MODE", "team")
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

    k = ask("What is HUID on gold jewellery?")           # supervisor -> knowledge agent (RAG) -> supervisor
    assert "Knowledge agent" in k["payload"]["model_used"] and "gst_billing_and_compliance.md" in k["content"]
    assert k["content"].startswith("Supervisor: HUID is a 6-digit hallmark code [1].")
    s = ask("Why did profit drop compared with last month?")
    assert s["payload"]["model_used"].endswith("Sales agent") and "Sales and Profit Specialist" in s["content"]
    g = ask("Hello there, good morning")                  # the supervisor answers by itself
    assert g["payload"]["model_used"].endswith("Accountant") and "Good morning" in g["content"]
    i = ask("How is ER-1005 doing?")
    assert "Inventory agent" in i["payload"]["model_used"]
    both = ask("Why is revenue down, and should I reorder fewer bangles?")   # two specialists at once
    assert both["payload"]["model_used"].endswith("Sales agent + Purchasing agent")
    # specialists are tools of the supervisor: the supervisor saw their answers come back
    hub = [e for e in scripted.log if "Head Accountant" in e["agent"]]
    assert {"ask_inventory_agent", "ask_sales_agent", "ask_purchasing_agent", "ask_knowledge_agent"} <= set(hub[0]["bound"])
    assert any(set(e["tools_seen"]) == {"ask_purchasing_agent", "ask_sales_agent"} for e in hub)


def test_chat_accountant_answers_with_the_conversation_and_tools(api, scripted):
    """The default chat: one accountant agent, every data tool, the conversation in its prompt; no instant tables."""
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

    p = ask("What was my net profit this month, by category?")     # was an instant table; now the accountant
    assert p["payload"]["model_used"].endswith("Accountant") and "from the snapshot" in p["content"]
    w = ask("Why is ER-1005 selling so fast?")
    assert '"label":"ER-1005"' in w["content"].replace(" ", "")
    lo = ask("No, I asked for the least selling item across category")
    assert '"order":"lowest"' in lo["content"].replace(" ", "")
    acc = [e for e in scripted.log if "Personal Accountant" in e["agent"]]
    assert {"rank_designs_by_sales", "get_label_details", "get_inventory_health", "search_knowledge"} <= set(acc[0]["bound"])
    assert not [e for e in scripted.log if "Head Accountant" in e["agent"]]    # no supervisor hop


def test_mcp_http_endpoint_requires_token_and_lists_tools(client, owner):
    hdr = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    assert client.post("/mcp", json=body, headers=hdr).status_code == 401
    r = client.post("/mcp", json=body, headers={**hdr, **owner})
    assert r.status_code == 200, r.text
    names = [t["name"] for t in r.json()["result"]["tools"]]
    assert "get_label_details" in names and "search_knowledge" in names and len(names) == 17
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "search_knowledge", "arguments": {"query": "GST on imitation jewellery", "k": 2}}}
    res = client.post("/mcp", json=call, headers={**hdr, **owner}).json()["result"]
    payload = json.loads(res["content"][0]["text"])
    assert payload["results"][0]["source"] == "gst_billing_and_compliance.md"
    for method, key, count in (("resources/list", "resources", 7), ("prompts/list", "prompts", 9)):
        listed = client.post("/mcp", json={"jsonrpc": "2.0", "id": 3, "method": method, "params": {}},
                             headers={**hdr, **owner}).json()["result"][key]
        assert len(listed) == count, method
    bad = client.post("/mcp", json={**call, "params": {"name": "get_label_details", "arguments": {"label": "NO-1"}}},
                      headers={**hdr, **owner}).json()["result"]
    assert bad["isError"] is True and "No design" in bad["content"][0]["text"]


def test_skills_follow_the_agent_skills_format():
    from app.ai.agents.registry import ALL_SPECS
    from app.ai.agents.skills import all_skills, skills_prompt

    skills = all_skills()   # parsing validates frontmatter, names and folders
    assert len(skills) == 9 and all(s.description for s in skills.values())
    for spec in ALL_SPECS:
        text = skills_prompt(spec.skills)
        assert skills["output-rules"].body in text and "---" not in text.splitlines()[0]


def test_rag_hybrid_retrieval_and_report_memory(api):
    from langchain_core.retrievers import BaseRetriever

    from app.rag import get_kb

    kb = get_kb()
    kb.build_vector_index()
    assert kb.status()["vector_index"] is True
    retriever = kb.as_retriever(k=3)
    assert isinstance(retriever, BaseRetriever) and set(retriever.retrievers) == {"bm25", "vector"}
    top = retriever.invoke("When do families avoid buying jewellery?")
    assert any(d.metadata["source"] == "seasons_and_festivals.md" for d in top)
    assert all(d.metadata["matched"] and d.metadata["score"] > 0 for d in top)
    assert kb.search("how do I cancel a bill", k=1)[0].metadata["source"] == "kraftly_user_guide.md"
    # a finished insights report becomes retrievable memory
    api.post("/admin/demo-data", {})
    run = api.post("/insights/runs", {}).json()
    _wait(api, run["job_id"])
    from app.core.tenant import shop_scope

    q = "insights report headline sold out"
    with shop_scope(1):
        mem = kb.search(q, k=3, kinds=["report"])
    assert mem and mem[0].metadata["kind"] == "report" and mem[0].metadata["shop_id"] == 1
    with shop_scope(2):                                   # another shop never sees this shop's reports
        assert kb.search(q, k=3, kinds=["report"]) == []
    assert kb.search(q, k=3, kinds=["report"]) == []      # no shop: shared trade knowledge only
