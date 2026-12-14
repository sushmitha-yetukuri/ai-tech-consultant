import json
from pathlib import Path

def test_eval_cases_are_present_and_reference_metrics_are_not_fabricated() -> None:
    cases = [json.loads(line) for line in Path("evaluation/cases.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(cases) == 25
    assert len({case["case_id"] for case in cases}) == 25
    assert {"feasibility_classification", "approval_enforcement", "estimate_error_reference", "change_detection"} <= {case["category"] for case in cases}
    assert all(case["reference_hours"] is None for case in cases)
    assert all(case["expected_feasibility"] is None for case in cases)
    assert any(case["baseline_transcript"] == "a.txt" for case in cases)
