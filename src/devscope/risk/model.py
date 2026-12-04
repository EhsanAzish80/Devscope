"""Small, inspectable logistic risk model with optional repository calibration."""

from __future__ import annotations

import json
import math
import sqlite3
from dataclasses import asdict, dataclass
from importlib.resources import files
from typing import Any, cast

from devscope.risk.features import PRFeatures


@dataclass(frozen=True)
class RiskScore:
    risk: float
    calibration: str
    contributions: dict[str, float]


class RiskModel:
    """A loaded model and one point-in-time repository calibration."""

    def __init__(self, connection: sqlite3.Connection, *, as_of: int) -> None:
        self.connection = connection
        self.as_of = as_of
        self.config = load_weights()
        self.fitted = _repo_platt(connection, as_of)

    def score(self, features: PRFeatures) -> RiskScore:
        values = asdict(features)
        contributions: dict[str, float] = {}
        for name, weight in self.config["weights"].items():
            value = values[name]
            if value is None:
                continue
            stats = self.config["standardization"][name]
            contributions[name] = float(weight) * (float(value) - stats["mean"]) / stats["scale"]
        raw = float(self.config["intercept"]) + sum(contributions.values())
        calibration = "repo" if self.fitted is not None else "global"
        a, b = self.fitted or (
            float(self.config["platt"]["a"]),
            float(self.config["platt"]["b"]),
        )
        return RiskScore(round(_sigmoid(a * raw + b), 6), calibration, contributions)


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp = math.exp(value)
    return exp / (1.0 + exp)


def load_weights() -> dict[str, Any]:
    return cast(
        dict[str, Any],
        json.loads(files("devscope.risk").joinpath("weights.json").read_text(encoding="utf-8")),
    )


def _repo_platt(connection: sqlite3.Connection, as_of: int) -> tuple[float, float] | None:
    fixes = int(
        connection.execute(
            "SELECT COUNT(DISTINCT b.fix_sha) FROM bug_intro b "
            "JOIN commits c ON c.sha = b.fix_sha WHERE c.landed_at < ?",
            (as_of,),
        ).fetchone()[0]
    )
    if fixes < 30:
        return None
    rows = connection.execute(
        "SELECT additions + deletions, "
        "CASE WHEN sha IN (SELECT DISTINCT fix_sha FROM bug_intro) THEN 1 ELSE 0 END "
        "FROM commits WHERE landed_at < ? ORDER BY landed_at",
        (as_of,),
    ).fetchall()
    a, b = 1.0, 0.0
    for _step in range(20):
        gaa = gab = gbb = ga = gb = 0.0
        for raw, label in rows:
            x, y = math.log1p(float(raw)), int(label)
            p = _sigmoid(a * x + b)
            variance = max(p * (1.0 - p), 1e-8)
            ga += (p - y) * x
            gb += p - y
            gaa += variance * x * x
            gab += variance * x
            gbb += variance
        determinant = gaa * gbb - gab * gab
        if abs(determinant) < 1e-12:
            break
        a -= (gbb * ga - gab * gb) / determinant
        b -= (-gab * ga + gaa * gb) / determinant
    return max(-4.0, min(4.0, a)), max(-8.0, min(8.0, b))


def score(features: PRFeatures, connection: sqlite3.Connection, *, as_of: int) -> RiskScore:
    """Compatibility wrapper for scoring one file."""
    return RiskModel(connection, as_of=as_of).score(features)
