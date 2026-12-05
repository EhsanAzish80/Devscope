"""Benchmark method evaluation and reproducible report artifacts."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from devscope.bench.fit import raw_score
from devscope.bench.metrics import (
    MethodResult,
    bootstrap_median_ci,
    effort_aware_popt,
    random_recall_mean,
    recall_at_k,
    repo_medians,
)
from devscope.bench.replay import ReplayRow

METHODS = ("devscope-v2", "random", "size-only", "churn-only", "devscope-0.3")


def evaluate(rows: list[ReplayRow], weights: dict[str, Any]) -> list[MethodResult]:
    """Evaluate every method on identical eligible evaluation units."""
    grouped: dict[tuple[str, str], list[ReplayRow]] = defaultdict(list)
    for row in rows:
        if row.split == "evaluation":
            grouped[(row.repo, row.unit)].append(row)
    results: list[MethodResult] = []
    for (repo, unit), items in grouped.items():
        if len(items) < 4 or not any(item.bug_lines for item in items):
            continue
        bug_lines = {item.path: item.bug_lines for item in items}
        changed_lines = {item.path: item.additions + item.deletions for item in items}
        paths = sorted(bug_lines)
        rankings = {
            "devscope-v2": [item.path for item in sorted(items, key=lambda row: (-raw_score(row, weights), row.path))],
            "size-only": [item.path for item in sorted(items, key=lambda row: (-changed_lines[row.path], row.path))],
            "churn-only": [item.path for item in sorted(items, key=lambda row: (-float(row.features["churn_90d"] or 0.0), row.path))],
            "devscope-0.3": [item.path for item in sorted(items, key=lambda row: (-(changed_lines[row.path] * (1.0 + float(row.features["churn_90d"] or 0.0))), row.path))],
        }
        random_recall = random_recall_mean(paths, bug_lines, seed=int(unit[:16], 16))
        for method in METHODS:
            if method == "random":
                recall, popt = random_recall, 0.5
            else:
                ranking = rankings[method]
                recall = recall_at_k(ranking, bug_lines)
                popt = effort_aware_popt(ranking, bug_lines, changed_lines)
            results.append(
                MethodResult(repo, unit, method, recall, popt, sum(bug_lines.values()), len(items))
            )
    return results


def summary(results: list[MethodResult], holdout: set[str]) -> dict[str, Any]:
    """Summarize repo-level medians, with unseen repositories as the headline."""
    output: dict[str, Any] = {"methods": {}, "headline": {}}
    for method in METHODS:
        method_rows = [row for row in results if row.method == method]
        medians = repo_medians(method_rows, lambda row: row.recall_at_3)
        popt_medians = repo_medians(method_rows, lambda row: row.popt)
        held = [value for repo, value in medians.items() if repo in holdout]
        trained = [value for repo, value in medians.items() if repo not in holdout]
        held_popt = [value for repo, value in popt_medians.items() if repo in holdout]
        trained_popt = [value for repo, value in popt_medians.items() if repo not in holdout]
        output["methods"][method] = {
            "held_out_recall_at_3": bootstrap_median_ci(held),
            "training_recall_at_3": bootstrap_median_ci(trained),
            "held_out_popt": bootstrap_median_ci(held_popt),
            "training_popt": bootstrap_median_ci(trained_popt),
            "repositories": medians,
            "repository_popt": popt_medians,
        }
    v2 = output["methods"]["devscope-v2"]["repositories"]
    random = output["methods"]["random"]["repositories"]
    lifts = [v2[repo] / random[repo] for repo in holdout if repo in v2 and random.get(repo, 0) > 0]
    lift = bootstrap_median_ci(lifts)
    held_v2 = output["methods"]["devscope-v2"]["held_out_recall_at_3"][0]
    held_size = output["methods"]["size-only"]["held_out_recall_at_3"][0]
    versus_size = held_v2 / held_size - 1.0 if held_size > 0 else 0.0
    output["headline"] = {
        "held_out_lift_at_3": lift,
        "held_out_repositories_scored": len(lifts),
        "held_out_v2_vs_size_only": versus_size,
        "gate_passed": lift[0] >= 2.0 and versus_size >= 0.30,
    }
    return output


def write_artifacts(
    directory: Path, results: list[MethodResult], report: dict[str, Any]
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "per-merge.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(MethodResult.__dataclass_fields__))
        writer.writeheader()
        for result in results:
            writer.writerow(result.__dict__)
    (directory / "summary.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    headline = report["headline"]["held_out_lift_at_3"]
    comparison = report["headline"]["held_out_v2_vs_size_only"]
    gate = "PASS" if report["headline"]["gate_passed"] else "FAIL"
    markdown = (
        "# Devscope P3 backtest\n\n"
        f"Held-out median Lift@3: **{headline[0]:.2f}** "
        f"(95% bootstrap CI {headline[1]:.2f}-{headline[2]:.2f}).\n\n"
        f"Relative to size-only median Recall@3: **{comparison:+.1%}**. "
        f"Product gate: **{gate}**.\n\n"
        f"Eligible held-out repositories: "
        f"**{report['headline']['held_out_repositories_scored']}**.\n\n"
        "The headline is computed only on repositories excluded entirely from fitting. "
        "Features use strict `landed_at < as_of`; labels may use fixes landing within the "
        "following 12 months. Raw merge-level results are in `per-merge.csv`.\n"
    )
    (directory / "methodology.md").write_text(markdown, encoding="utf-8")
