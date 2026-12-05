"""Frozen P3b retest and separate co-change utility measurement."""

from __future__ import annotations

import csv
import json
import random
import sqlite3
import statistics
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from devscope.bench.fit import raw_score
from devscope.bench.metrics import effort_aware_popt, recall_at_k
from devscope.bench.replay import (
    DAY,
    HISTORY_DAYS,
    LABEL_DAYS,
    ReplayRow,
    _changes_between,
    replay_units,
)
from devscope.index.git_reader import GitReader
from devscope.index.store import IndexStore
from devscope.risk.features import cochange_partners, pr_features
from devscope.szz.filters import is_source_path

P3B_SEED = 20_261_204
P3B_EVALUATION_DAYS = 2 * 365
P3B_MAX_UNITS = 40
P3B_SCHEMA_VERSION = 1
COCHANGE_DAYS = 30


@dataclass(frozen=True)
class P3BResult:
    repo: str
    unit: str
    method: str
    recall_at_3: float
    popt: float
    positive_files: int
    changed_files: int


@dataclass(frozen=True)
class CochangeResult:
    repo: str
    unit: str
    path: str
    partner: str
    included: bool
    fixed_within_30d: bool
    confidence: float
    support: int


def replay_repository_p3b(
    repo_name: str, root: Path, pinned_sha: str, index_path: Path
) -> tuple[list[ReplayRow], list[CochangeResult], int]:
    """Replay the frozen 24-month window with binary file labels."""
    git = GitReader(root)
    with IndexStore(index_path) as store:
        pinned = store.connection.execute(
            "SELECT landed_at FROM commits WHERE sha = ?", (pinned_sha,)
        ).fetchone()
        if pinned is None:
            raise ValueError(f"{repo_name}: pinned SHA is absent from the index")
        evaluation_end = int(pinned[0]) - LABEL_DAYS * DAY
        evaluation_start = evaluation_end - P3B_EVALUATION_DAYS * DAY
        required_start = evaluation_start - HISTORY_DAYS * DAY
        indexed = {
            str(row[0]): int(row[1])
            for row in store.connection.execute("SELECT sha, landed_at FROM commits")
        }
        required = set(
            git.run(
                git.root,
                "rev-list",
                "--topo-order",
                f"--since-as-filter=@{required_start}",
                pinned_sha,
            ).splitlines()
        )
        if not required.issubset(indexed):
            raise ValueError(f"{repo_name}: index does not cover the P3b history window")

        rows_by_unit: dict[str, list[ReplayRow]] = {}
        cochanges: list[CochangeResult] = []
        for unit in replay_units(git, pinned_sha, store.connection, indexed=indexed):
            if not evaluation_start <= unit.landed_at < evaluation_end:
                continue
            changes = [
                change
                for change in _changes_between(git, unit.base, unit.sha)
                if is_source_path(change.path)
            ]
            if not changes:
                continue
            changed_paths = {change.path for change in changes}
            labels = _binary_ground_truth(store.connection, unit.members, unit.landed_at)
            unit_rows: list[ReplayRow] = []
            for change in changes:
                feature = pr_features(
                    store.connection,
                    change.path,
                    unit.author_email,
                    changed_paths,
                    change.additions,
                    change.deletions,
                    as_of=unit.landed_at,
                    graph_enabled=True,
                )
                unit_rows.append(
                    ReplayRow(
                        repo_name,
                        unit.sha,
                        unit.landed_at,
                        change.path,
                        change.additions,
                        change.deletions,
                        asdict(feature),
                        int(change.path in labels),
                        True,
                        "evaluation",
                    )
                )
                for partner in cochange_partners(
                    store.connection,
                    change.path,
                    as_of=unit.landed_at,
                    min_support=3,
                    min_confidence=0.5,
                ):
                    cochanges.append(
                        CochangeResult(
                            repo_name,
                            unit.sha,
                            change.path,
                            partner.partner,
                            partner.partner in changed_paths,
                            _partner_fixed(
                                store.connection,
                                partner.partner,
                                unit.landed_at,
                                unit.landed_at + COCHANGE_DAYS * DAY,
                            ),
                            partner.confidence,
                            partner.support,
                        )
                    )
            if len(unit_rows) >= 4 and labels:
                rows_by_unit[unit.sha] = unit_rows

        eligible = len(rows_by_unit)
        selected = sorted(rows_by_unit)
        if len(selected) > P3B_MAX_UNITS:
            selected = sorted(
                random.Random(f"{P3B_SEED}:{repo_name}").sample(selected, P3B_MAX_UNITS)
            )
        return [row for unit in selected for row in rows_by_unit[unit]], cochanges, eligible


def _binary_ground_truth(
    connection: sqlite3.Connection, members: Sequence[str], landed_at: int
) -> set[str]:
    placeholders = ",".join("?" for _ in members)
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT DISTINCT b.intro_path FROM bug_intro b "
            "JOIN commits c ON c.sha = b.fix_sha WHERE b.intro_sha IN ("
            + placeholders
            + ") AND c.landed_at > ? AND c.landed_at <= ?",
            (*members, landed_at, landed_at + LABEL_DAYS * DAY),
        )
    }


def _partner_fixed(
    connection: sqlite3.Connection, partner: str, start: int, end: int
) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM bug_intro b JOIN commits c ON c.sha = b.fix_sha "
            "JOIN file_changes f ON f.commit_sha = b.fix_sha "
            "WHERE f.path = ? AND c.landed_at > ? AND c.landed_at <= ? LIMIT 1",
            (partner, start, end),
        ).fetchone()
        is not None
    )


def evaluate_p3b(rows: Sequence[ReplayRow], weights: dict[str, Any]) -> list[P3BResult]:
    grouped: dict[tuple[str, str], list[ReplayRow]] = defaultdict(list)
    for row in rows:
        grouped[(row.repo, row.unit)].append(row)
    results: list[P3BResult] = []
    for (repo, unit), items in sorted(grouped.items()):
        labels = {item.path: int(item.bug_lines > 0) for item in items}
        changed = {item.path: item.additions + item.deletions for item in items}
        rankings = {
            "devscope-v2": [
                item.path
                for item in sorted(items, key=lambda item: (-raw_score(item, weights), item.path))
            ],
            "size-only": [
                item.path for item in sorted(items, key=lambda item: (-changed[item.path], item.path))
            ],
        }
        for method, ranking in rankings.items():
            results.append(
                P3BResult(
                    repo,
                    unit,
                    method,
                    recall_at_k(ranking, labels),
                    effort_aware_popt(ranking, labels, changed),
                    sum(labels.values()),
                    len(items),
                )
            )
    return results


def stratified_paired_ci(
    pairs: Mapping[str, Sequence[tuple[float, float]]],
    *,
    transform: Callable[[Sequence[tuple[float, float]]], float] | None = None,
    samples: int = 10_000,
    seed: int = P3B_SEED,
) -> tuple[float, float, float]:
    """Resample repositories, then paired units within each repository."""
    if not pairs:
        return (0.0, 0.0, 0.0)
    statistic = transform or (
        lambda values: statistics.fmean(left - right for left, right in values)
    )
    repos = sorted(pairs)

    def corpus_value(chosen: Sequence[str], rng: random.Random | None = None) -> float:
        repo_values = []
        for repo in chosen:
            values = list(pairs[repo])
            if rng is not None:
                values = rng.choices(values, k=len(values))
            repo_values.append(statistic(values))
        return statistics.fmean(repo_values)

    point = corpus_value(repos)
    rng = random.Random(seed)
    boot = sorted(corpus_value(rng.choices(repos, k=len(repos)), rng) for _ in range(samples))
    return point, boot[int(0.025 * (samples - 1))], boot[int(0.975 * (samples - 1))]


def summarize_p3b(
    results: Sequence[P3BResult],
    cochanges: Sequence[CochangeResult],
    holdout: set[str],
    counts: dict[str, dict[str, int]],
) -> dict[str, Any]:
    by_key = {(row.repo, row.unit, row.method): row for row in results}
    held_pairs: dict[str, list[tuple[float, float]]] = defaultdict(list)
    all_pairs: dict[str, list[tuple[float, float]]] = defaultdict(list)
    wins = ties = losses = 0
    for repo, unit, method in sorted(by_key):
        if method != "devscope-v2":
            continue
        v2 = by_key[(repo, unit, "devscope-v2")]
        size = by_key[(repo, unit, "size-only")]
        pair = (v2.recall_at_3, size.recall_at_3)
        all_pairs[repo].append(pair)
        if repo in holdout:
            held_pairs[repo].append(pair)
        wins += v2.recall_at_3 > size.recall_at_3
        ties += v2.recall_at_3 == size.recall_at_3
        losses += v2.recall_at_3 < size.recall_at_3
    primary = stratified_paired_ci(held_pairs)

    co_summary = summarize_cochange(cochanges)
    return {
        "primary_gate": {
            "metric": "held-out file-level Recall@3, devscope-v2 minus size-only",
            "paired_difference": primary,
            "passed": primary[1] > 0.0,
            "held_out_repositories_scored": len(held_pairs),
        },
        "protocol": {"seed": P3B_SEED, "max_units_per_repo": P3B_MAX_UNITS},
        "units_per_repo": counts,
        "all_corpus": {
            "paired_difference": stratified_paired_ci(all_pairs),
            "wins": wins,
            "ties": ties,
            "losses": losses,
            "mean_popt": {
                method: statistics.fmean(row.popt for row in results if row.method == method)
                for method in ("devscope-v2", "size-only")
            },
        },
        "cochange": co_summary,
    }


def summarize_cochange(rows: Sequence[CochangeResult]) -> dict[str, Any]:
    grouped: dict[str, list[CochangeResult]] = defaultdict(list)
    for row in rows:
        grouped[row.repo].append(row)
    paired: dict[str, list[tuple[float, float]]] = {}
    for repo, items in grouped.items():
        omitted = [float(item.fixed_within_30d) for item in items if not item.included]
        included = [float(item.fixed_within_30d) for item in items if item.included]
        if omitted and included:
            paired[repo] = [(statistics.fmean(omitted), statistics.fmean(included))]
    omitted_all = [row for row in rows if not row.included]
    included_all = [row for row in rows if row.included]
    omitted_rate = statistics.fmean(float(row.fixed_within_30d) for row in omitted_all) if omitted_all else 0.0
    included_rate = statistics.fmean(float(row.fixed_within_30d) for row in included_all) if included_all else 0.0
    ratio_ci = _stratified_rate_ratio(grouped)
    return {
        "omitted": {"events": len(omitted_all), "misses": sum(row.fixed_within_30d for row in omitted_all), "rate": omitted_rate},
        "included": {"events": len(included_all), "misses": sum(row.fixed_within_30d for row in included_all), "rate": included_rate},
        "omitted_vs_included_rate_ratio": ratio_ci,
        "paired_repository_rate_difference": stratified_paired_ci(paired),
        "paired_repositories": len(paired),
    }


def _stratified_rate_ratio(
    grouped: Mapping[str, Sequence[CochangeResult]],
    *,
    samples: int = 10_000,
    seed: int = P3B_SEED,
) -> tuple[float, float, float]:
    """Bootstrap the pooled omitted/included miss-rate ratio by repository."""
    omitted = [row for rows in grouped.values() for row in rows if not row.included]
    included = [row for rows in grouped.values() for row in rows if row.included]
    if not omitted or not included:
        return (0.0, 0.0, 0.0)
    included_rate = statistics.fmean(float(row.fixed_within_30d) for row in included)
    point = (
        statistics.fmean(float(row.fixed_within_30d) for row in omitted) / included_rate
        if included_rate > 0
        else 0.0
    )
    repos = sorted(grouped)
    counts = {
        repo: (
            sum(row.fixed_within_30d for row in rows if not row.included),
            sum(not row.included for row in rows),
            sum(row.fixed_within_30d for row in rows if row.included),
            sum(row.included for row in rows),
        )
        for repo, rows in grouped.items()
    }
    rng = random.Random(seed)
    boot: list[float] = []
    for _ in range(samples):
        selected = [counts[repo] for repo in rng.choices(repos, k=len(repos))]
        omitted_misses = sum(item[0] for item in selected)
        omitted_events = sum(item[1] for item in selected)
        included_misses = sum(item[2] for item in selected)
        included_events = sum(item[3] for item in selected)
        if omitted_events and included_events and included_misses:
            boot.append(
                (omitted_misses / omitted_events) / (included_misses / included_events)
            )
    if not boot:
        return (point, 0.0, 0.0)
    boot.sort()
    return point, boot[int(0.025 * (len(boot) - 1))], boot[int(0.975 * (len(boot) - 1))]


def write_p3b_artifacts(
    directory: Path,
    results: Sequence[P3BResult],
    cochanges: Sequence[CochangeResult],
    report: dict[str, Any],
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name, rows, fields in (
        ("per-merge.csv", results, list(P3BResult.__dataclass_fields__)),
        ("cochange.csv", cochanges, list(CochangeResult.__dataclass_fields__)),
    ):
        with (directory / name).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow(asdict(row))
    (directory / "summary.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    primary = report["primary_gate"]
    difference = primary["paired_difference"]
    cochange = report["cochange"]
    ratio = cochange["omitted_vs_included_rate_ratio"]
    lines = [
        "# Devscope P3b final retest",
        "",
        "## Primary gate",
        "",
        f"Held-out file-level Recall@3, v2 minus size-only: **{difference[0]:+.3f}** "
        f"(95% repository-stratified paired bootstrap CI {difference[1]:+.3f} to {difference[2]:+.3f}).",
        f"Gate: **{'PASS' if primary['passed'] else 'FAIL'}**.",
        "",
        "## Units per held-out repository",
        "",
        "| Repository | Eligible | Sampled |",
        "| --- | ---: | ---: |",
    ]
    lines.extend(
        f"| {repo} | {values['eligible']} | {values['sampled']} |"
        for repo, values in report["units_per_repo"].items()
        if values["holdout"]
    )
    lines.extend(
        [
            "",
            "## Co-change utility",
            "",
            f"Omitted-partner miss rate: **{cochange['omitted']['rate']:.2%}** "
            f"({cochange['omitted']['misses']}/{cochange['omitted']['events']}).",
            f"Included-partner miss rate: **{cochange['included']['rate']:.2%}** "
            f"({cochange['included']['misses']}/{cochange['included']['events']}).",
            f"Rate ratio: **{ratio[0]:.2f}** (95% CI {ratio[1]:.2f} to {ratio[2]:.2f}).",
            "",
            f"Fixed sampling seed: `{P3B_SEED}`. Raw paired rankings are in `per-merge.csv`; "
            "raw partner events are in `cochange.csv`.",
        ]
    )
    (directory / "methodology.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
