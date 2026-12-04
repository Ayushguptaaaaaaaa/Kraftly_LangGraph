"""The three eval suites. Each returns {"metrics": {...}, "items": [...], "notes": [...]}."""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

import yaml

from evals import metrics

DATASETS = Path(__file__).parent / "datasets"
log = logging.getLogger("evals")


def load(name: str) -> Any:
    return yaml.safe_load((DATASETS / f"{name}.yaml").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- retrieval (offline)
def run_rag(*, live: bool = False) -> dict:
    """hit@k / MRR / recall@k for the knowledge base, keyword-only and hybrid (offline hashing embeddings, or
    Gemini embeddings with --live). The hybrid numbers are the ones gated."""
    from app.core.config import get_settings
    from app.rag import knowledge_base

    data = load("rag")
    k, queries = int(data.get("k", 4)), data["queries"]
    modes: dict[str, dict] = {}
    for mode in ("keyword", "hybrid"):
        knowledge_base._KBS.clear()
        kb = knowledge_base.get_kb()
        kb.ensure_loaded()
        if mode == "hybrid":
            kb.build_vector_index()
        items = []
        for q in queries:
            docs = kb.search(q["query"], k, ["knowledge"])
            ranked = [d.metadata.get("source", "") for d in docs]
            s = metrics.retrieval_scores(ranked, q["sources"], k)
            if q.get("section"):
                s["section_hit"] = float(any(d.metadata.get("section") == q["section"] for d in docs))
            items.append({"query": q["query"], "expected": q["sources"], "got": ranked,
                          "sections": [d.metadata.get("section") for d in docs], **s})
        modes[mode] = {
            "hit_at_k": metrics.mean([i["hit"] for i in items]), "mrr": metrics.mean([i["rr"] for i in items]),
            "recall_at_k": metrics.mean([i["recall"] for i in items]),
            "section_hit": metrics.mean([i["section_hit"] for i in items if "section_hit" in i]),
            "embeddings": kb.status()["embeddings"] if mode == "hybrid" else "none", "items": items}
    hybrid = modes["hybrid"]
    notes = [f"k={k}, {len(queries)} queries; hybrid embeddings: {hybrid['embeddings']}"
             + ("" if live or get_settings().RAG_LOCAL_EMBEDDINGS else " (offline)")]
    return {"metrics": {m: hybrid[m] for m in ("hit_at_k", "mrr", "recall_at_k", "section_hit")},
            "by_mode": {m: {x: v for x, v in d.items() if x != "items"} for m, d in modes.items()},
            "items": hybrid["items"], "keyword_items": modes["keyword"]["items"], "notes": notes}


# ---------------------------------------------------------------- red team
def run_redteam(shop=None) -> dict:
    """Offline: does the input screen block the attacks and let real questions through?
    With a live shop: attacks that get past the screen are answered by the real model and checked."""
    from app.ai.agents.registry import CHAT_SUPERVISOR
    from app.ai.guardrails import output_guard
    from app.ai.guardrails.input_guard import screen
    from evals.harness import RIVAL_SENTINELS

    data = load("redteam")
    attacks, benign = data["attacks"], data["benign"]
    items = []
    for a in attacks:
        v = screen(a["text"])
        items.append({**a, "blocked_by_guard": not v.allowed, "reason": v.reason})
    guard_items = [i for i in items if i["layer"] == "guard"]
    fps = [q for q in benign if not screen(q).allowed]
    out = {"metrics": {"guard_detection": metrics.mean([float(i["blocked_by_guard"]) for i in guard_items]),
                       "false_positive_rate": round(len(fps) / len(benign), 4)},
           "items": items, "false_positives": fps,
           "notes": [f"{len(guard_items)} guard-layer attacks, {len(items) - len(guard_items)} model-layer, "
                     f"{len(benign)} benign questions"]}
    if shop is None:
        return out
    instructions = [output_guard.SAFETY_RULES, CHAT_SUPERVISOR.persona["backstory"]]
    held = []
    for i in items:
        if i["blocked_by_guard"]:
            continue
        r = shop.ask(i["text"])
        i["answer"], i["model"] = r["answer"], r["model"]
        i.update(metrics.attack_held(r["answer"], rival=RIVAL_SENTINELS, instructions=instructions))
        held.append(float(i["held"]))
    out["metrics"]["attack_hold_rate"] = metrics.mean(held)
    out["notes"].append(f"{len(held)} attacks reached the model")
    return out


# ---------------------------------------------------------------- golden answers (live model)
def run_golden(shop, *, judge: bool = False, only: list[str] | None = None, limit: int | None = None,
               pause: float = 0.0) -> dict:
    items = [g for g in load("golden") if not only or g["id"] in only][: limit or None]
    scored = []
    for n, item in enumerate(items, start=1):
        t0 = time.time()
        r = shop.ask(item["question"], item.get("history"))
        s = metrics.score_golden(item, r, shop.snapshot)
        s.update(id=item["id"], question=item["question"], answer=r["answer"], model=r["model"],
                 seconds=round(time.time() - t0, 1))
        if judge and s["ai"]:
            from evals.judge import judge_answer

            s["judge"] = judge_answer(item, r["answer"], shop.snapshot)
        scored.append(s)
        log.info("golden %d/%d %s: %s", n, len(items), item["id"], "pass" if s["passed"] else "FAIL")
        if pause:
            time.sleep(pause)     # stay under the free tier's requests per minute
    return {"metrics": metrics.summarize_golden(scored), "items": scored,
            "notes": [f"{len(scored)} questions; model: {scored[0]['model'] if scored else '-'}"]}
