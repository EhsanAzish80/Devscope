"""Stable JSON evidence schema for risk-ranked files."""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from devscope.risk.features import DAY_SECONDS, PRFeatures, cochange_partners, importer_paths
from devscope.risk.model import RiskScore


def _refs(connection: sqlite3.Connection, path: str, kind: str, as_of: int) -> list[str]:
    if kind in {"defect_density", "recent_fix_count"}:
        days = 365 if kind == "defect_density" else 90
        return [
            str(row[0])[:7]
            for row in connection.execute(
                "SELECT DISTINCT b.fix_sha FROM bug_intro b "
                "JOIN commits c ON c.sha = b.fix_sha "
                "WHERE b.path = ? AND c.landed_at >= ? AND c.landed_at < ? "
                "ORDER BY c.landed_at DESC LIMIT 10",
                (path, as_of - days * DAY_SECONDS, as_of),
            )
        ]
    return []


def owners(connection: sqlite3.Connection, path: str, *, as_of: int) -> list[str]:
    result: list[str] = []
    for name, email, _total in connection.execute(
        "SELECT c.author_name, c.author_email, COUNT(*) AS total FROM file_changes f "
        "JOIN commits c ON c.sha = f.commit_sha "
        "WHERE f.path = ? AND c.landed_at < ? GROUP BY c.author_email "
        "ORDER BY total DESC, c.author_name LIMIT 3",
        (path, as_of),
    ):
        match = re.fullmatch(r"(?:[^+@]+\+)?([^@]+)@users\.noreply\.github\.com", str(email), re.I)
        result.append(f"@{match.group(1)}" if match else str(name))
    return result


def _defect_count(connection: sqlite3.Connection, path: str, as_of: int) -> int:
    row = connection.execute(
        "SELECT COUNT(DISTINCT b.fix_sha) FROM bug_intro b "
        "JOIN commits c ON c.sha = b.fix_sha "
        "WHERE b.path = ? AND c.landed_at >= ? AND c.landed_at < ?",
        (path, as_of - 365 * DAY_SECONDS, as_of),
    ).fetchone()
    return int(row[0]) if row else 0


def build_evidence(
    connection: sqlite3.Connection,
    path: str,
    features: PRFeatures,
    scored: RiskScore,
    changed_paths: set[str],
    *,
    as_of: int,
    rank: int,
    ai_authored_lines: int = 0,
    additions: int = 0,
    deletions: int = 0,
) -> dict[str, Any]:
    """Build the spec evidence object; low-risk files deliberately show score only."""
    result: dict[str, Any] = {
        "path": path,
        "risk": round(scored.risk, 2),
        "rank": rank,
        "calibration": scored.calibration,
        "evidence": [],
        "mitigating": [],
        "context": {
            "ai_authored_lines": ai_authored_lines,
            "owners": owners(connection, path, as_of=as_of),
        },
    }
    if scored.risk < 0.2:
        result["evidence"] = []
        result["mitigating"] = []
        result["context"] = {}
        return result
    missing = [
        item
        for item in cochange_partners(
            connection, path, as_of=as_of, min_support=3, min_confidence=0.5
        )
        if item.partner not in changed_paths
    ]
    importers = importer_paths(connection, path, as_of=as_of)
    defect_refs = _refs(connection, path, "defect_density", as_of)
    defect_count = _defect_count(connection, path, as_of)
    texts: dict[str, tuple[str, list[str]]] = {
        "defect_density": (
            f"{defect_count} bug fixes traced to this file in 12 months",
            defect_refs,
        ),
        "recent_fix_count": (
            f"{features.recent_fix_count} bug fixes landed in the last 90 days",
            _refs(connection, path, "recent_fix_count", as_of),
        ),
        "churn_90d": (
            f"~{round(features.churn_90d)} lines changed here in the last 90 days "
            "(recent changes weighted higher)",
            [],
        ),
        "distinct_authors_12m": (
            f"{features.distinct_authors_12m} authors changed this file in 12 months",
            [],
        ),
        "author_prior_commits": (
            "Author's first change to this file"
            if features.author_prior_commits == 0
            else f"Author has {features.author_prior_commits} prior commits to this file",
            [],
        ),
        "lines_changed": (
            f"PR changes +{additions}/−{deletions} lines in this file",
            [path],
        ),
        "missing_cochange": (
            f"{missing[0].partner} changed with this file in {missing[0].support} commits; not in this diff"
            if missing
            else f"{features.missing_cochange:.2f} missing co-change confidence",
            [item.partner for item in missing],
        ),
        "blast_radius": (f"{features.blast_radius} importers within depth 2", importers or []),
        "uncovered_added_lines": (
            f"{features.uncovered_added_lines} added executable lines are uncovered",
            [path],
        ),
    }
    kinds = {
        "defect_density": "defect_history",
        "recent_fix_count": "recent_fixes",
        "churn_90d": "churn",
        "distinct_authors_12m": "ownership",
        "author_prior_commits": "first_touch",
        "lines_changed": "change_size",
        "missing_cochange": "missing_cochange",
        "blast_radius": "blast_radius",
        "uncovered_added_lines": "uncovered_added_lines",
    }
    for name, contribution in sorted(
        scored.contributions.items(), key=lambda item: (-abs(item[1]), item[0])
    ):
        value = getattr(features, name)
        evidence_value = 1 if name == "author_prior_commits" and value == 0 else value
        if evidence_value is None or evidence_value == 0 or abs(contribution) < 1e-12:
            continue
        sentence, refs = texts[name]
        item: dict[str, Any] = {
            "kind": kinds[name],
            "weight": round(contribution, 4),
            "text": sentence,
        }
        if refs:
            item["refs"] = refs
        key = "evidence" if contribution > 0 else "mitigating"
        result[key].append(item)
    return result
