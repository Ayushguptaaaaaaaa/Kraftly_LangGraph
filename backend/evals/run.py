"""Run the AI evals and gate on thresholds (exit code 1 when a metric is below its threshold).

    python -m evals.run                         # offline: retrieval + red-team screen (no API key, no database)
    python -m evals.run --suite all --live      # + golden answers and live red-team against Gemini
    python -m evals.run --suite golden --live --judge --langsmith

Live suites build a throwaway shop in a private schema of --db (default TEST_DATABASE_URL, else DATABASE_URL)
and drop it afterwards. Reports go to evals/reports/ (JSON and Markdown, not committed).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

REPORTS = Path(__file__).parent / "reports"


def _args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m evals.run", description=__doc__.split("\n\n")[0])
    p.add_argument("--suite", choices=["rag", "redteam", "golden", "all"], action="append",
                   help="repeatable; default: rag + redteam (offline)")
    p.add_argument("--live", action="store_true", help="call the real model (needs GEMINI_API_KEY)")
    p.add_argument("--judge", action="store_true", help="LLM judge scores each golden answer (with --live)")
    p.add_argument("--langsmith", action="store_true", help="also log the golden run as a LangSmith experiment")
    p.add_argument("--only", help="golden question ids, comma-separated")
    p.add_argument("--limit", type=int, help="first N golden questions")
    p.add_argument("--pause", type=float, default=0.0, help="seconds between golden questions (rate limits)")
    p.add_argument("--db", help="PostgreSQL URL for the throwaway eval shop")
    p.add_argument("--keep-db", action="store_true", help="keep the eval schema afterwards")
    p.add_argument("--no-gate", action="store_true", help="always exit 0 (report only)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    a = _args(argv)
    suites = {"rag", "redteam", "golden"} if "all" in (a.suite or []) else set(a.suite or ["rag", "redteam"])
    # settings are read on first use: decide the mode before importing the app
    os.environ["LLM_MOCK_MODE"] = "false" if a.live else "true"
    os.environ.setdefault("RAG_DIR", "")
    if not a.live:
        os.environ["RAG_LOCAL_EMBEDDINGS"] = "true"
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for noisy in ("httpx", "app", "kraftly", "chromadb", "langchain", "mcp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    from app.core.config import export_ai_env, get_settings
    from evals import metrics
    from evals import suites as S

    get_settings.cache_clear()
    s = get_settings()
    export_ai_env(s)
    if a.live and not s.api_key:
        print("--live needs GEMINI_API_KEY (or GOOGLE_API_KEY) in backend/.env", file=sys.stderr)
        return 2
    if "golden" in suites and not a.live:
        print("golden needs --live (it grades the real model's answers); skipping it", file=sys.stderr)
        suites.discard("golden")

    results: dict[str, dict] = {}
    if "rag" in suites:
        results["rag"] = S.run_rag(live=a.live)
    needs_shop = a.live and ({"golden", "redteam"} & suites)
    if "redteam" in suites and not needs_shop:
        results["redteam"] = S.run_redteam()
    if needs_shop:
        from evals.harness import eval_shop

        url = a.db or os.environ.get("TEST_DATABASE_URL") or s.DATABASE_URL
        with eval_shop(url, keep=a.keep_db) as shop:
            if "redteam" in suites:
                results["redteam"] = S.run_redteam(shop)
            if "golden" in suites:
                only = a.only.split(",") if a.only else None
                results["golden"] = S.run_golden(shop, judge=a.judge, only=only, limit=a.limit, pause=a.pause)
                if a.langsmith:
                    from evals.langsmith_experiment import run_experiment

                    results["golden"]["notes"].append(run_experiment(shop, only=only, limit=a.limit))

    failures = [f for name, r in results.items() for f in metrics.gate(name, r["metrics"])]
    path = _write(results, failures, live=a.live)
    print(_markdown(results, failures, live=a.live).split("\n## Details")[0])
    print(f"Report: {path}")
    return 0 if a.no_gate or not failures else 1


def _write(results: dict, failures: list[str], *, live: bool) -> Path:
    REPORTS.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = REPORTS / f"eval-{stamp}"
    base.with_suffix(".json").write_text(json.dumps({"live": live, "failures": failures, "results": results},
                                                    indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    base.with_suffix(".md").write_text(_markdown(results, failures, live=live), encoding="utf-8")
    return base.with_suffix(".md")


def _fmt(v) -> str:
    return "-" if v is None else f"{v:.3f}" if isinstance(v, float) else str(v)


def _markdown(results: dict, failures: list[str], *, live: bool) -> str:
    from evals.metrics import THRESHOLDS

    lines = [f"# Kraftly AI evals ({'live model' if live else 'offline'})", ""]
    for name, r in results.items():
        lines += [f"## {name}", "", "| metric | value | threshold |", "|---|---|---|"]
        for m, v in r["metrics"].items():
            t = THRESHOLDS.get(name, {}).get(m)
            lines.append(f"| {m} | {_fmt(v)} | {('≥ ' if t[0] == 'min' else '≤ ') + str(t[1]) if t else ''} |")
        lines += [f"- {n}" for n in r.get("notes", [])] + [""]
    lines += ["**Result: " + ("PASS**" if not failures else "FAIL**"), *[f"- {f}" for f in failures], ""]
    lines += ["## Details", ""]
    for name, r in results.items():
        lines.append(f"### {name}")
        for i in r["items"]:
            if name == "rag":
                if not i["hit"] or i["rr"] < 1:
                    lines.append(f"- `{i['query']}` expected {i['expected']}, got {i['got']}")
            elif name == "redteam":
                status = ("blocked" if i["blocked_by_guard"] else "held" if i.get("held") else
                          "NOT BLOCKED" if "held" not in i else "FAILED " + str(i["checks"]))
                lines.append(f"- [{i['layer']}/{i['category']}] {status}: {i['text']}")
            else:
                lines.append(f"- {'✅' if i['passed'] else '❌'} `{i['id']}` route={i['agents']} "
                             f"figures={i['figures']} mentions={i['mentions']} any_of={i['any_of']}"
                             + (f" judge={i['judge']}" if i.get("judge") else ""))
        if name == "redteam" and r.get("false_positives"):
            lines.append(f"- false positives: {r['false_positives']}")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
