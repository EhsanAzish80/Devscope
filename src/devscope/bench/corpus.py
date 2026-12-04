"""Load and validate the pinned P3 benchmark corpus proposal."""

from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path
from typing import Any, cast

CORPUS_PATH = Path(__file__).with_name("corpus.yaml")


def load_corpus(path: Path = CORPUS_PATH) -> dict[str, Any]:
    """Load the JSON-compatible YAML corpus without a runtime YAML dependency."""
    return cast(dict[str, Any], json.loads(path.read_text()))


def validate_corpus(corpus: dict[str, Any]) -> list[str]:
    """Return all structural or acceptance errors in a corpus proposal."""
    errors: list[str] = []
    repos = corpus.get("repositories", [])
    if len(repos) != 50:
        errors.append(f"expected 50 repositories, found {len(repos)}")

    names = [repo.get("repo", "") for repo in repos]
    if len(names) != len(set(names)):
        errors.append("repository names must be unique")

    expected_languages = {"Python": 15, "TypeScript/JavaScript": 12, "Go": 8, "Swift": 8, "Rust": 7}
    actual_languages = Counter(repo.get("language") for repo in repos)
    if dict(actual_languages) != expected_languages:
        errors.append(f"language spread is {dict(actual_languages)}, expected {expected_languages}")

    style_counts: Counter[str] = Counter()
    for repo in repos:
        name = repo.get("repo", "<unknown>")
        sha = repo.get("sha", "")
        if len(sha) != 40 or any(char not in "0123456789abcdef" for char in sha):
            errors.append(f"{name}: sha must be a full lowercase commit hash")
        if repo.get("commit_count", 0) < 2_000:
            errors.append(f"{name}: fewer than 2,000 commits")
        audit = repo.get("fix_audit", {})
        if audit.get("match_rate", 0.0) < 0.05:
            errors.append(f"{name}: fewer than 5% fix-pattern matches")
        if audit.get("sample_size") != 20 or audit.get("real_fixes", 0) < 15:
            errors.append(f"{name}: fix-message sample failed the 15/20 floor")
        if repo.get("single_project") is not True:
            errors.append(f"{name}: must be audited as one project")
        if repo.get("vendored_generated_percent", 100.0) > 20.0:
            errors.append(f"{name}: vendored/generated code exceeds 20%")
        style_counts.update(repo.get("merge_styles", []))

    for style in ("merge", "squash", "rebase"):
        if style_counts[style] < 10:
            errors.append(f"only {style_counts[style]} repositories demonstrate {style} merges")

    holdout = corpus.get("holdout", {})
    seed = holdout.get("seed")
    expected_holdout = sorted(
        random.Random(seed).sample(sorted(names, key=str.lower), holdout.get("size", 0)),
        key=str.lower,
    )
    if holdout.get("repositories") != expected_holdout:
        errors.append("holdout does not match the recorded fixed-seed selection")
    if any(name not in names for name in holdout.get("repositories", [])):
        errors.append("holdout contains a repository outside the corpus")
    return errors
