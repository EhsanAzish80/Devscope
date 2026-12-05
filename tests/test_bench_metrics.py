from __future__ import annotations

from devscope.bench.metrics import (
    MethodResult,
    bootstrap_median_ci,
    effort_aware_popt,
    lift_at_k,
    random_recall_mean,
    recall_at_k,
    repo_medians,
)


def test_ranking_metrics_reward_early_bug_lines_without_rewarding_size() -> None:
    bugs = {"small.py": 8, "large.py": 1, "clean.py": 0, "other.py": 1}
    lines = {"small.py": 5, "large.py": 500, "clean.py": 20, "other.py": 10}
    best = ["small.py", "other.py", "large.py", "clean.py"]
    assert recall_at_k(best, bugs) == 1.0
    assert effort_aware_popt(best, bugs, lines) > effort_aware_popt(list(reversed(best)), bugs, lines)
    random_recall = random_recall_mean(best, bugs, seed=7)
    assert lift_at_k(best, random_recall, bugs) > 1.0


def test_bootstrap_and_repo_aggregation_are_reproducible() -> None:
    assert bootstrap_median_ci([1.0, 2.0, 3.0], samples=500) == bootstrap_median_ci(
        [1.0, 2.0, 3.0], samples=500
    )
    rows = [
        MethodResult("a", "1", "v2", 0.2, 0.4, 1, 4),
        MethodResult("a", "2", "v2", 0.8, 0.6, 1, 4),
        MethodResult("b", "3", "v2", 0.9, 0.7, 1, 4),
    ]
    assert repo_medians(rows, lambda row: row.recall_at_3) == {"a": 0.5, "b": 0.9}
