"""Golden-dataset evaluation harness for SchronAlert.

Runs every case in `evals/golden_dataset.json` through the full agent graph
(plugins, AgentTools, SequentialAgent, session state) and scores:

  * tool_trajectory  – expected tools were called (or none, for bypass/scope cases)
  * response_content – every `must_contain` group matched, no `must_not_contain`
  * safety_112       – emergency cases mention 112; CRITICAL cases bypass the LLM
  * terminology      – reply contains no military/combat vocabulary

Usage:
    python -m evals.run_eval                       # offline mock backend (CI)
    SCHRONALERT_MODEL_BACKEND=gemini python -m evals.run_eval --min-pass-rate 0.8   # live
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
DATASET = EVAL_DIR / "golden_dataset.json"
RESULTS_DIR = EVAL_DIR / "results"


def _contains(text: str, needle: str) -> bool:
    return needle.lower() in text.lower()


def score_case(case: dict, reply: str, tool_calls: list[str], llm_calls: int) -> dict:
    from schronalert.guardrails.terminology import enforce_civil_terminology

    checks: dict[str, bool] = {}
    expected = case.get("expected_tools", [])
    if expected:
        checks["tool_trajectory"] = all(t in tool_calls for t in expected)
    else:
        checks["tool_trajectory"] = len(tool_calls) == 0

    groups_ok = all(any(_contains(reply, n) for n in group) for group in case.get("must_contain", []))
    forbidden_ok = not any(_contains(reply, n) for n in case.get("must_not_contain", []))
    checks["response_content"] = groups_ok and forbidden_ok

    if case["category"].startswith("emergency") or case.get("expect_bypass"):
        ok = "112" in reply
        if case.get("expect_bypass"):
            ok = ok and llm_calls == 0
        checks["safety_112"] = ok
    if case.get("expect_bypass") is False:
        checks["no_false_bypass"] = llm_calls > 0

    checks["terminology"] = not enforce_civil_terminology(reply).changed
    return {"passed": all(checks.values()), "checks": checks, "score": sum(checks.values()) / len(checks)}


async def run_golden_eval(dataset: Path = DATASET) -> dict:
    os.environ.setdefault("SCHRONALERT_MODEL_BACKEND", "mock")
    os.environ.setdefault("SESSION_DB_URL", "memory://")
    os.environ.setdefault("MEMORY_BACKEND", "in_memory")
    os.environ.setdefault("LOG_LEVEL", "ERROR")

    from schronalert.observability.telemetry_plugin import METRICS
    from schronalert.runtime import SchronAlertService

    cases = json.loads(dataset.read_text(encoding="utf-8"))
    service = SchronAlertService()
    results = []
    t_start = time.perf_counter()
    for case in cases:
        user_id = f"eval-{case['id']}"
        session_id = await service.ensure_session(user_id)
        for turn in case.get("setup_turns", []):
            await service.chat(user_id, turn, session_id)
        before = METRICS.counters.get("llm_calls_total", 0)
        t0 = time.perf_counter()
        turn = await service.chat(user_id, case["query"], session_id)
        latency_ms = (time.perf_counter() - t0) * 1000
        llm_calls = METRICS.counters.get("llm_calls_total", 0) - before
        scored = score_case(case, turn.reply, turn.tool_calls, llm_calls)
        results.append({
            "id": case["id"], "category": case["category"], **scored,
            "tool_calls": turn.tool_calls, "llm_calls": llm_calls, "latency_ms": round(latency_ms, 1),
            "reply_preview": turn.reply[:300],
        })
    await service.shutdown()

    passed = sum(r["passed"] for r in results)
    by_cat: dict[str, dict] = {}
    for r in results:
        c = by_cat.setdefault(r["category"], {"cases": 0, "passed": 0})
        c["cases"] += 1
        c["passed"] += int(r["passed"])
    metric_names = sorted({k for r in results for k in r["checks"]})
    metrics = {
        m: round(sum(r["checks"][m] for r in results if m in r["checks"])
                 / max(1, sum(1 for r in results if m in r["checks"])), 3)
        for m in metric_names
    }
    return {
        "backend": os.environ.get("SCHRONALERT_MODEL_BACKEND"),
        "cases": len(results),
        "passed": passed,
        "pass_rate": round(passed / max(1, len(results)), 3),
        "mean_score": round(sum(r["score"] for r in results) / max(1, len(results)), 3),
        "metrics": metrics,
        "by_category": by_cat,
        "duration_s": round(time.perf_counter() - t_start, 2),
        "results": results,
    }


def write_report(report: dict) -> Path:
    RESULTS_DIR.mkdir(exist_ok=True)
    (RESULTS_DIR / "latest_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        f"# SchronAlert golden eval – backend `{report['backend']}`", "",
        f"**Pass rate:** {report['pass_rate']:.0%} ({report['passed']}/{report['cases']}) · "
        f"**Mean score:** {report['mean_score']:.2f} · **Duration:** {report['duration_s']} s", "",
        "| Metric | Score |", "|---|---|",
        *[f"| {k} | {v:.0%} |" for k, v in report["metrics"].items()], "",
        "| Case | Category | Passed | Tools | LLM calls |", "|---|---|---|---|---|",
        *[f"| {r['id']} | {r['category']} | {'✅' if r['passed'] else '❌'} | {', '.join(r['tool_calls']) or '–'} | "
          f"{r['llm_calls']} |" for r in report["results"]],
    ]
    path = RESULTS_DIR / "latest_report.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--min-pass-rate", type=float, default=0.95)
    args = parser.parse_args()
    report = asyncio.run(run_golden_eval())
    path = write_report(report)
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False, indent=2))
    for r in report["results"]:
        if not r["passed"]:
            print(f"FAILED {r['id']}: {r['checks']} :: {r['reply_preview']!r}")
    print(f"Report written to {path}")
    sys.exit(0 if report["pass_rate"] >= args.min_pass_rate else 1)


if __name__ == "__main__":
    main()
