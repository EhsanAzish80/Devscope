"""Leakage-free benchmark metrics and deterministic bootstrap summaries."""

from __future__ import annotations

import random
import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class MethodResult:
    repo: str
    unit: str
    method: str
    recall_at_3: float
    popt: float
    bug_lines: int
    changed_files: int


def recall_at_k(ranking: Sequence[str], bug_lines: dict[str, int], k: int = 3) -> float:
    """Return the share of labelled bug lines found in the first ``k`` files."""
    total = sum(max(0, value) for value in bug_lines.values())
    if total == 0:
        return 0.0
    found = sum(max(0, bug_lines.get(path, 0)) for path in ranking[:k])
    return found / total


def lift_at_k(
    ranking: Sequence[str], random_recall: float, bug_lines: dict[str, int], k: int = 3
) -> float:
    """Return recall lift over the mean random baseline."""
    recall = recall_at_k(ranking, bug_lines, k)
    return recall / random_recall if random_recall > 0 else 0.0


def effort_aware_popt(
    ranking: Sequence[str], bug_lines: dict[str, int], changed_lines: dict[str, int]
) -> float:
    """Return normalized area under the cumulative bug-lines/effort curve."""
    paths = [path for path in ranking if path in changed_lines]
    total_bugs = sum(max(0, bug_lines.get(path, 0)) for path in paths)
    total_effort = sum(max(1, changed_lines[path]) for path in paths)
    if total_bugs == 0 or total_effort == 0:
        return 0.0

    def area(order: Sequence[str]) -> float:
        x = 0.0
        y = 0.0
        result = 0.0
        for path in order:
            next_x = x + max(1, changed_lines[path]) / total_effort
            next_y = y + max(0, bug_lines.get(path, 0)) / total_bugs
            result += (next_x - x) * (y + next_y) / 2.0
            x, y = next_x, next_y
        return result

    optimal = sorted(paths, key=lambda path: (-bug_lines.get(path, 0), changed_lines[path], path))
    worst = list(reversed(optimal))
    low, high = area(worst), area(optimal)
    return 0.0 if high == low else max(0.0, min(1.0, (area(paths) - low) / (high - low)))


def random_recall_mean(
    paths: Sequence[str], bug_lines: dict[str, int], *, shuffles: int = 100, seed: int
) -> float:
    """Return a reproducible mean random Recall@3."""
    rng = random.Random(seed)
    values: list[float] = []
    for _ in range(shuffles):
        order = list(paths)
        rng.shuffle(order)
        values.append(recall_at_k(order, bug_lines))
    return statistics.fmean(values) if values else 0.0


def bootstrap_median_ci(
    values: Sequence[float], *, seed: int = 20261204, samples: int = 10_000
) -> tuple[float, float, float]:
    """Return median and percentile 95% bootstrap confidence interval."""
    if not values:
        return (0.0, 0.0, 0.0)
    rng = random.Random(seed)
    medians = sorted(
        statistics.median(rng.choices(values, k=len(values))) for _ in range(samples)
    )
    return (
        float(statistics.median(values)),
        float(medians[int(0.025 * (samples - 1))]),
        float(medians[int(0.975 * (samples - 1))]),
    )


def repo_medians(
    results: Sequence[MethodResult], value: Callable[[MethodResult], float]
) -> dict[str, float]:
    """Aggregate merge-level values within repositories before corpus statistics."""
    grouped: dict[str, list[float]] = {}
    for result in results:
        grouped.setdefault(result.repo, []).append(value(result))
    return {repo: float(statistics.median(items)) for repo, items in grouped.items()}
