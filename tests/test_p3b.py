from __future__ import annotations

from devscope.bench.fit import FEATURES
from devscope.bench.p3b import (
    CochangeResult,
    P3BResult,
    evaluate_p3b,
    stratified_paired_ci,
    summarize_cochange,
    summarize_p3b,
)
from devscope.bench.replay import ReplayRow


def _row(unit: str, path: str, size: int, score: float, labelled: bool) -> ReplayRow:
    features = dict.fromkeys(FEATURES, 0.0)
    features["lines_changed"] = score
    return ReplayRow(
        "held/repo", unit, 100, path, size, 0, features, int(labelled), True, "evaluation"
    )


def _weights() -> dict[str, object]:
    return {
        "intercept": 0.0,
        "weights": {name: (1.0 if name == "lines_changed" else 0.0) for name in FEATURES},
        "standardization": {name: {"mean": 0.0, "scale": 1.0} for name in FEATURES},
    }


def test_p3b_uses_binary_file_recall_on_identical_units() -> None:
    rows = [
        _row("a" * 40, "small.py", 1, 4.0, True),
        _row("a" * 40, "large.py", 100, 1.0, False),
        _row("a" * 40, "two.py", 20, 3.0, True),
        _row("a" * 40, "three.py", 10, 2.0, False),
    ]
    results = evaluate_p3b(rows, _weights())
    assert {(row.method, row.recall_at_3) for row in results} == {
        ("devscope-v2", 1.0),
        ("size-only", 0.5),
    }
    assert {row.unit for row in results} == {"a" * 40}


def test_stratified_bootstrap_is_paired_and_repo_balanced() -> None:
    pairs = {"small": [(1.0, 0.0)], "large": [(0.0, 1.0)] * 20}
    point, low, high = stratified_paired_ci(pairs, samples=500)
    assert point == 0.0
    assert low <= point <= high


def test_primary_summary_leads_with_held_out_paired_difference() -> None:
    results = [
        P3BResult("held/repo", "u", "devscope-v2", 1.0, 0.8, 1, 4),
        P3BResult("held/repo", "u", "size-only", 0.0, 0.2, 1, 4),
    ]
    report = summarize_p3b(
        results,
        [],
        {"held/repo"},
        {"held/repo": {"eligible": 80, "sampled": 40, "holdout": 1}},
    )
    assert next(iter(report)) == "primary_gate"
    assert report["primary_gate"]["paired_difference"][0] == 1.0
    assert report["primary_gate"]["passed"] is True
    assert report["units_per_repo"]["held/repo"]["sampled"] == 40


def test_cochange_reports_omitted_to_included_ratio() -> None:
    rows = [
        CochangeResult("repo", "u1", "a", "b", False, True, 0.8, 4),
        CochangeResult("repo", "u2", "a", "b", False, False, 0.8, 4),
        CochangeResult("repo", "u3", "a", "b", True, False, 0.8, 4),
        CochangeResult("repo", "u4", "a", "b", True, True, 0.8, 4),
    ]
    report = summarize_cochange(rows)
    assert report["omitted"] == {"events": 2, "misses": 1, "rate": 0.5}
    assert report["included"] == {"events": 2, "misses": 1, "rate": 0.5}
    assert report["omitted_vs_included_rate_ratio"][0] == 1.0
