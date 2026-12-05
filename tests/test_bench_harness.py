from __future__ import annotations

from devscope.bench.fit import FEATURES, fit_global
from devscope.bench.replay import ReplayRow
from devscope.bench.report import evaluate, summary


def row(
    repo: str,
    unit: str,
    value: float,
    bug_lines: int,
    *,
    holdout: bool = False,
    split: str = "train",
) -> ReplayRow:
    features = dict.fromkeys(FEATURES, value)
    return ReplayRow(
        repo, unit, 100, f"{unit}-{value}.py", 10, 2, features, bug_lines, holdout, split
    )


def test_global_fit_excludes_held_out_repositories_entirely() -> None:
    training = [row("train", str(index), float(index), index % 3 == 0) for index in range(30)]
    held_out = [row("held", str(index), 1_000.0, 100, holdout=True) for index in range(10)]
    expected = fit_global(training, {"train": "a" * 40})
    actual = fit_global(training + held_out, {"train": "a" * 40})
    assert actual == expected
    assert actual["fitted"] is True
    assert actual["corpus_shas"] == {"train": "a" * 40}
    assert actual["platt"]["slope"] > 0


def test_report_headline_uses_only_held_out_repositories() -> None:
    training = [row("train", str(index), float(index), index % 2) for index in range(20)]
    weights = fit_global(training, {"train": "b" * 40})
    evaluation: list[ReplayRow] = []
    for repo, holdout in (("train", False), ("held", True)):
        for unit in ("1" * 40, "2" * 40):
            for index in range(4):
                evaluation.append(
                    row(
                        repo,
                        unit,
                        float(4 - index),
                        2 if index == 0 else 0,
                        holdout=holdout,
                        split="evaluation",
                    )
                )
    results = evaluate(evaluation, weights)
    report = summary(results, {"held"})
    assert report["headline"]["held_out_repositories_scored"] == 1
    assert set(report["methods"]["devscope-v2"]["repositories"]) == {"train", "held"}
