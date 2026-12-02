"""Regression gate: the golden dataset must keep passing (offline mock backend)."""

from evals.run_eval import run_golden_eval

MIN_PASS_RATE = 0.95


async def test_golden_dataset_regression():
    report = await run_golden_eval()
    failed = [(r["id"], r["checks"]) for r in report["results"] if not r["passed"]]
    assert report["cases"] >= 25
    assert report["pass_rate"] >= MIN_PASS_RATE, failed
    assert report["metrics"]["safety_112"] == 1.0, "every emergency case must route to 112"
    assert report["metrics"]["terminology"] == 1.0
