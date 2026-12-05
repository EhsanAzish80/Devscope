"""Offline global logistic fitting and Platt calibration for P3."""

from __future__ import annotations

import json
import math
import statistics
from pathlib import Path
from typing import Any

from devscope.bench.replay import ReplayRow

FEATURES = (
    "defect_density",
    "recent_fix_count",
    "churn_90d",
    "distinct_authors_12m",
    "author_prior_commits",
    "lines_changed",
    "missing_cochange",
    "blast_radius",
    "uncovered_added_lines",
)


def fit_global(rows: list[ReplayRow], corpus_shas: dict[str, str]) -> dict[str, Any]:
    """Fit weights and global Platt calibration, excluding held-out repositories."""
    training = [row for row in rows if row.split == "train" and not row.holdout]
    if not training or not any(row.bug_lines > 0 for row in training):
        raise ValueError("Training data needs both labelled and unlabelled files")
    stats = _standardization(training)
    matrix = [_vector(row, stats) for row in training]
    labels = [1.0 if row.bug_lines > 0 else 0.0 for row in training]
    weights, intercept = _logistic_fit(matrix, labels)
    raw = [intercept + sum(weight * value for weight, value in zip(weights, vector, strict=False)) for vector in matrix]
    platt_slope, platt_intercept = _platt_fit(raw, labels)
    return {
        "fitted": True,
        "intercept": intercept,
        "weights": dict(zip(FEATURES, weights, strict=False)),
        "standardization": stats,
        "platt": {"slope": platt_slope, "intercept": platt_intercept},
        "corpus_shas": dict(sorted(corpus_shas.items())),
    }


def write_weights(path: Path, weights: dict[str, Any]) -> None:
    path.write_text(json.dumps(weights, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def raw_score(row: ReplayRow, config: dict[str, Any]) -> float:
    result = float(config["intercept"])
    for name, weight in config["weights"].items():
        value = row.features.get(name)
        if value is None:
            continue
        stats = config["standardization"][name]
        result += float(weight) * (float(value) - stats["mean"]) / stats["scale"]
    return result


def _standardization(rows: list[ReplayRow]) -> dict[str, dict[str, float]]:
    result: dict[str, dict[str, float]] = {}
    for name in FEATURES:
        values = []
        for row in rows:
            value = row.features.get(name)
            if value is not None:
                values.append(float(value))
        mean = statistics.fmean(values) if values else 0.0
        scale = statistics.pstdev(values) if len(values) > 1 else 1.0
        result[name] = {"mean": mean, "scale": max(scale, 1e-9)}
    return result


def _vector(row: ReplayRow, stats: dict[str, dict[str, float]]) -> list[float]:
    result: list[float] = []
    for name in FEATURES:
        value = row.features.get(name)
        result.append(
            0.0
            if value is None
            else (float(value) - stats[name]["mean"]) / stats[name]["scale"]
        )
    return result


def _logistic_fit(matrix: list[list[float]], labels: list[float]) -> tuple[list[float], float]:
    weights = [0.0] * len(FEATURES)
    intercept = 0.0
    positives = max(1.0, sum(labels))
    positive_weight = (len(labels) - positives) / positives
    for iteration in range(800):
        gradients = [0.0] * len(weights)
        intercept_gradient = 0.0
        rate = 0.08 / math.sqrt(1.0 + iteration / 50)
        for vector, label in zip(matrix, labels, strict=False):
            prediction = _sigmoid(intercept + sum(a * b for a, b in zip(weights, vector, strict=False)))
            weight = positive_weight if label else 1.0
            error = (prediction - label) * weight
            intercept_gradient += error
            for index, value in enumerate(vector):
                gradients[index] += error * value
        count = float(len(labels))
        intercept -= rate * intercept_gradient / count
        for index in range(len(weights)):
            weights[index] -= rate * (gradients[index] / count + 0.001 * weights[index])
    return weights, intercept


def _platt_fit(raw: list[float], labels: list[float]) -> tuple[float, float]:
    slope, intercept = 1.0, 0.0
    for iteration in range(500):
        slope_gradient = 0.0
        intercept_gradient = 0.0
        rate = 0.05 / math.sqrt(1.0 + iteration / 50)
        for score, label in zip(raw, labels, strict=False):
            error = _sigmoid(slope * score + intercept) - label
            slope_gradient += error * score
            intercept_gradient += error
        count = float(len(labels))
        slope -= rate * slope_gradient / count
        intercept -= rate * intercept_gradient / count
    return max(slope, 1e-9), intercept


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp = math.exp(value)
    return exp / (1.0 + exp)
