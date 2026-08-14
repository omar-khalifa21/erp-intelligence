import json
from pathlib import Path

from sugarmesh.simulator import ScenarioResult, render_report, run_suite


def test_named_and_seeded_scenarios_pass(tmp_path: Path) -> None:
    results = run_suite(tmp_path, (11, 23))
    assert len(results) == 9
    assert all(result.passed for result in results), [result.error for result in results]
    report = render_report(results)
    assert "9/9 scenarios passed" in report
    assert "lost_ack_duplicate" in report
    assert "synthetic" in report.lower()


def test_simulator_observations_are_json_serializable(tmp_path: Path) -> None:
    results = run_suite(tmp_path, (37,))
    json.dumps([result.model_dump(mode="json") for result in results], sort_keys=True)


def test_committed_report_matches_raw_results_exactly() -> None:
    root = Path("research/simulator-v1")
    raw = json.loads((root / "raw-results.json").read_text(encoding="utf-8"))
    results = [ScenarioResult.model_validate(item) for item in raw["results"]]
    assert (root / "report.md").read_text(encoding="utf-8") == render_report(results)
