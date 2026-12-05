from __future__ import annotations

import sqlite3

from devscope.bench.fit import FEATURES, fit_global
from devscope.bench.replay import (
    DAY,
    HISTORY_DAYS,
    TRAIN_DAYS,
    ReplayRow,
    ReplayUnit,
    _ground_truth,
)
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
    features: dict[str, float | int | None] = dict.fromkeys(FEATURES, value)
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
    assert report["headline"]["held_out_v2_vs_size_only"] == 0.0
    assert report["headline"]["gate_passed"] is False
    assert "held_out_popt" in report["methods"]["devscope-v2"]
    assert set(report["methods"]["devscope-v2"]["repositories"]) == {"train", "held"}


def test_replay_requires_product_history_before_the_training_window() -> None:
    assert 2 * TRAIN_DAYS + HISTORY_DAYS == 2_191


def test_ground_truth_uses_fix_landing_time_and_original_path() -> None:
    connection = sqlite3.connect(":memory:")
    connection.executescript(
        """
        CREATE TABLE commits (sha TEXT PRIMARY KEY, landed_at INTEGER NOT NULL);
        CREATE TABLE bug_intro (
            intro_sha TEXT NOT NULL, fix_sha TEXT NOT NULL, path TEXT NOT NULL,
            intro_path TEXT NOT NULL, lines TEXT NOT NULL, fix_ts INTEGER NOT NULL
        );
        """
    )
    landed_at = 10 * DAY
    connection.executemany(
        "INSERT INTO commits VALUES (?, ?)",
        (("in-window", landed_at + DAY), ("too-late", landed_at + 366 * DAY)),
    )
    connection.executemany(
        "INSERT INTO bug_intro VALUES (?, ?, ?, ?, ?, ?)",
        (
            ("intro", "in-window", "renamed.py", "original.py", "[1, 2]", 999 * DAY),
            ("intro", "too-late", "other.py", "ignored.py", "[3]", landed_at + DAY),
        ),
    )
    unit = ReplayUnit("intro", ("intro",), "base", landed_at, "author@example.com")

    assert _ground_truth(connection, unit) == {"original.py": 2}
