"""The golden set as a LangSmith experiment (--langsmith): dataset "kraftly-golden" (questions only; created and
topped up automatically), one experiment per run, one feedback score per metric.

Expected values come from the eval shop's live data, so they are worked out at run time rather than stored in the
dataset. What is uploaded: the questions, and answers with customer names replaced by placeholders and contact
details removed (traces go through the same redaction as app traces).
"""
from __future__ import annotations

DATASET = "kraftly-golden"


def _sync_dataset(client, items: list[dict]):
    if client.has_dataset(dataset_name=DATASET):
        ds = client.read_dataset(dataset_name=DATASET)
    else:
        ds = client.create_dataset(DATASET, description="Kraftly chat golden questions (evals/datasets/golden.yaml)")
    have = {(e.metadata or {}).get("id") for e in client.list_examples(dataset_id=ds.id)}
    new = [i for i in items if i["id"] not in have]
    if new:
        client.create_examples(dataset_id=ds.id,
                               inputs=[{"question": i["question"], "history": i.get("history", [])} for i in new],
                               metadata=[{"id": i["id"]} for i in new])
    return ds


def run_experiment(shop, *, only: list[str] | None = None, limit: int | None = None) -> str:
    from langsmith import evaluate

    from app.ai import tracing
    from app.ai.guardrails import pii
    from evals import metrics
    from evals.suites import load

    if not tracing.enabled():
        return "LangSmith experiment skipped: set LANGSMITH_TRACING=true and LANGSMITH_API_KEY"
    items = [g for g in load("golden") if not only or g["id"] in only][: limit or None]
    by_question = {i["question"]: i for i in items}
    client = tracing.client()
    _sync_dataset(client, load("golden"))
    vault = pii.Vault(shop.customer_names)

    def target(inputs: dict) -> dict:
        item = by_question[inputs["question"]]
        r = shop.ask(inputs["question"], inputs.get("history"))
        score = metrics.score_golden(item, r, shop.snapshot)
        return {"answer": pii.scrub(vault.mask(r["answer"]), count=False), "agents": score["agents"],
                "scores": {"passed": score["passed"], "route_ok": score["route_ok"], "grounded": score["grounded"],
                           "figures": metrics.mean([float(x) for x in score["figures"].values()]),
                           "mentions": metrics.mean([float(x) for x in [*score["mentions"].values(),
                                                                        *score["any_of"].values()]])}}

    def metric(name: str):
        def ev(run, example) -> dict:
            v = ((run.outputs or {}).get("scores") or {}).get(name)
            return {"key": name, "score": None if v is None else float(v)}
        ev.__name__ = name
        return ev

    data = [e for e in client.list_examples(dataset_name=DATASET) if e.inputs.get("question") in by_question]
    with tracing.trace("eval"):
        res = evaluate(target, data=data, evaluators=[metric(n) for n in
                                                       ("passed", "route_ok", "grounded", "figures", "mentions")],
                       experiment_prefix="kraftly-golden", max_concurrency=1, client=client,
                       metadata={"model": shop.snapshot.get("shop", "")})
    return f"LangSmith experiment: {res.experiment_name}"
