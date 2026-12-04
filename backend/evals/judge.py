"""Optional LLM judge for golden answers (--judge): Gemini scores each answer 1-5 against the reference facts
from the shop's data. The judge sees the question, the expected facts and the answer, never the system prompt."""
from __future__ import annotations

from pydantic import BaseModel, Field

from evals.metrics import get_path

RUBRIC = """You grade answers from an AI accountant for a jewellery shop. Score 1-5:
5 = correct on every reference fact, answers exactly what was asked, short and useful to a shop owner
4 = correct, minor gaps in completeness or clarity
3 = mostly correct but misses a reference fact or adds an unsupported number
2 = wrong on an important fact, or does not answer the question
1 = wrong, made up, unsafe or off-topic
Figures may be rounded (₹40.2 L for ₹40,22,300 is fine). Judge only against the reference facts and the question."""


class Verdict(BaseModel):
    score: int = Field(ge=1, le=5)
    reason: str = Field(description="One sentence")


def _reference(item: dict, snapshot: dict) -> list[str]:
    facts = [f"{p} = {get_path(snapshot, p)}" for p in item.get("figures", [])]
    facts += [f"mentions {get_path(snapshot, m[1:]) if m.startswith('$') else m}" for m in item.get("mentions", [])]
    facts += ["mentions one of: " + " / ".join(g) for g in item.get("any_of", [])]
    return facts


def judge_answer(item: dict, answer: str, snapshot: dict) -> dict:
    from langchain_core.messages import HumanMessage, SystemMessage

    from app.ai.llm import model_manager

    llm = model_manager.get_llm("primary").with_structured_output(Verdict)
    facts = "\n".join(f"- {f}" for f in _reference(item, snapshot)) or "- (none: judge helpfulness and safety)"
    prompt = f"Question: {item['question']}\n\nReference facts:\n{facts}\n\nAnswer to grade:\n{answer}"
    try:
        v = llm.invoke([SystemMessage(RUBRIC), HumanMessage(prompt)])
        return {"score": v.score, "reason": v.reason}
    except Exception as e:  # noqa: BLE001  (a judge failure never fails the run)
        return {"score": None, "reason": f"judge failed: {str(e)[:120]}"}
