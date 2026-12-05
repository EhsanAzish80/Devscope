"""Small, inspectable logistic risk model with global placeholder weights."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from importlib.resources import files
from typing import Any, cast

from devscope.risk.features import PRFeatures


@dataclass(frozen=True)
class RiskScore:
    risk: float
    raw: float
    calibration: str
    contributions: dict[str, float]


class RiskModel:
    """A loaded global model; P3 will fit and calibrate its weights."""

    def __init__(self) -> None:
        self.config = load_weights()
        self.fitted = bool(self.config["fitted"])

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
        calibrated = raw
        if self.fitted and "platt" in self.config:
            calibrated = (
                float(self.config["platt"]["slope"]) * raw
                + float(self.config["platt"]["intercept"])
            )
        return RiskScore(round(_sigmoid(calibrated), 6), raw, "global", contributions)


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


def score(features: PRFeatures) -> RiskScore:
    """Compatibility wrapper for scoring one file."""
    return RiskModel().score(features)
