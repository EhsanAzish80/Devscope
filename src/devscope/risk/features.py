"""Point-in-time risk features with no wall-clock reads."""

from __future__ import annotations

import json
import math
import sqlite3
from dataclasses import dataclass

DAY_SECONDS = 86_400


@dataclass(frozen=True)
class CochangeEvidence:
    """One point-in-time co-change relationship."""

    partner: str
    support: int
    confidence: float
    last_sha: str


@dataclass(frozen=True)
class HistoryFeatures:
    """History-backed inputs for the risk model at one timestamp."""

    defect_density: float
    recent_fix_count: int
    churn_90d: float
    distinct_authors_12m: int
    author_prior_commits: int
    missing_cochange: float


@dataclass(frozen=True)
class PRFeatures:
    """The nine model inputs for one changed file."""

    defect_density: float
    recent_fix_count: int
    churn_90d: float
    distinct_authors_12m: int
    author_prior_commits: int
    lines_changed: float
    missing_cochange: float
    blast_radius: int | None
    uncovered_added_lines: int | None


def _validate_as_of(as_of: int) -> None:
    if as_of < 0:
        raise ValueError("as_of must be a non-negative Unix timestamp")


def _decay(event_timestamp: int, as_of: int, half_life_days: int) -> float:
    age = max(0, as_of - event_timestamp)
    return float(0.5 ** (age / (half_life_days * DAY_SECONDS)))


def defect_density(
    connection: sqlite3.Connection,
    path: str,
    *,
    as_of: int,
    half_life_days: int = 180,
) -> float:
    """Return decayed SZZ lines divided by decayed touched lines at ``as_of``."""
    _validate_as_of(as_of)
    if half_life_days <= 0:
        raise ValueError("half_life_days must be positive")
    defect_lines = 0.0
    for lines, landed_at in connection.execute(
        "SELECT b.lines, c.landed_at FROM bug_intro b "
        "JOIN commits c ON c.sha = b.fix_sha "
        "WHERE b.path = ? AND c.landed_at < ?",
        (path, as_of),
    ):
        parsed = json.loads(str(lines))
        defect_lines += len(parsed) * _decay(int(landed_at), as_of, half_life_days)

    touched_lines = 0.0
    for additions, deletions, landed_at in connection.execute(
        "SELECT f.additions, f.deletions, c.landed_at "
        "FROM file_changes f JOIN commits c ON c.sha = f.commit_sha "
        "WHERE f.path = ? AND c.landed_at < ?",
        (path, as_of),
    ):
        touched_lines += (int(additions) + int(deletions)) * _decay(
            int(landed_at), as_of, half_life_days
        )
    return defect_lines / max(1.0, touched_lines)


def recent_fix_count(
    connection: sqlite3.Connection, path: str, *, as_of: int, window_days: int = 90
) -> int:
    """Count distinct SZZ fixes in the trailing window at ``as_of``."""
    _validate_as_of(as_of)
    cutoff = as_of - window_days * DAY_SECONDS
    row = connection.execute(
        "SELECT COUNT(DISTINCT b.fix_sha) FROM bug_intro b "
        "JOIN commits c ON c.sha = b.fix_sha "
        "WHERE b.path = ? AND c.landed_at >= ? AND c.landed_at < ?",
        (path, cutoff, as_of),
    ).fetchone()
    return int(row[0]) if row else 0


def churn_90d(connection: sqlite3.Connection, path: str, *, as_of: int) -> float:
    """Return recency-decayed line churn from the prior 90 days."""
    _validate_as_of(as_of)
    cutoff = as_of - 90 * DAY_SECONDS
    churn = 0.0
    for additions, deletions, landed_at in connection.execute(
        "SELECT f.additions, f.deletions, c.landed_at "
        "FROM file_changes f JOIN commits c ON c.sha = f.commit_sha "
        "WHERE f.path = ? AND c.landed_at >= ? AND c.landed_at < ?",
        (path, cutoff, as_of),
    ):
        churn += (int(additions) + int(deletions)) * _decay(int(landed_at), as_of, 90)
    return churn


def distinct_authors_12m(connection: sqlite3.Connection, path: str, *, as_of: int) -> int:
    """Count distinct authors in the 12 months ending at ``as_of``."""
    _validate_as_of(as_of)
    cutoff = as_of - 365 * DAY_SECONDS
    row = connection.execute(
        "SELECT COUNT(DISTINCT c.author_email) "
        "FROM file_changes f JOIN commits c ON c.sha = f.commit_sha "
        "WHERE f.path = ? AND c.landed_at >= ? AND c.landed_at < ?",
        (path, cutoff, as_of),
    ).fetchone()
    return int(row[0]) if row else 0


def author_prior_commits(
    connection: sqlite3.Connection, path: str, author_email: str, *, as_of: int
) -> int:
    """Count the author's commits to a file no later than ``as_of``."""
    _validate_as_of(as_of)
    row = connection.execute(
        "SELECT COUNT(DISTINCT c.sha) "
        "FROM file_changes f JOIN commits c ON c.sha = f.commit_sha "
        "WHERE f.path = ? AND c.author_email = ? AND c.landed_at < ?",
        (path, author_email, as_of),
    ).fetchone()
    return int(row[0]) if row else 0


def cochange_partners(
    connection: sqlite3.Connection,
    path: str,
    *,
    as_of: int,
    min_support: int = 1,
    min_confidence: float = 0.0,
) -> list[CochangeEvidence]:
    """Compute point-in-time co-change confidence without reading future commits."""
    _validate_as_of(as_of)
    denominator_row = connection.execute(
        "SELECT COUNT(DISTINCT f.commit_sha) "
        "FROM file_changes f JOIN commits c ON c.sha = f.commit_sha "
        "WHERE f.path = ? AND f.is_source = 1 AND c.landed_at < ?",
        (path, as_of),
    ).fetchone()
    denominator = int(denominator_row[0]) if denominator_row else 0
    if denominator == 0:
        return []

    rows = connection.execute(
        "SELECT f1.commit_sha, c.landed_at, f2.path "
        "FROM file_changes f1 "
        "JOIN file_changes f2 ON f2.commit_sha = f1.commit_sha AND f2.path != f1.path "
        "JOIN commits c ON c.sha = f1.commit_sha "
        "WHERE f1.path = ? AND f1.is_source = 1 AND f2.is_source = 1 "
        "AND c.files_changed <= 30 AND c.landed_at < ? "
        "ORDER BY c.landed_at, f1.commit_sha, f2.path",
        (path, as_of),
    )
    commits_by_partner: dict[str, set[str]] = {}
    last_by_partner: dict[str, str] = {}
    for commit_sha, _landed_at, partner in rows:
        partner_text = str(partner)
        commits_by_partner.setdefault(partner_text, set()).add(str(commit_sha))
        last_by_partner[partner_text] = str(commit_sha)

    evidence: list[CochangeEvidence] = []
    for partner, commits in commits_by_partner.items():
        support = len(commits)
        confidence = support / denominator
        if support >= min_support and confidence >= min_confidence:
            evidence.append(
                CochangeEvidence(partner, support, confidence, last_by_partner[partner])
            )
    return sorted(evidence, key=lambda item: (-item.confidence, -item.support, item.partner))


def missing_cochange_score(
    connection: sqlite3.Connection,
    path: str,
    changed_paths: set[str],
    *,
    as_of: int,
    min_support: int = 3,
    min_confidence: float = 0.5,
) -> float:
    """Sum confidence for established partners missing from the proposed change."""
    _validate_as_of(as_of)
    return sum(
        item.confidence
        for item in cochange_partners(
            connection,
            path,
            as_of=as_of,
            min_support=min_support,
            min_confidence=min_confidence,
        )
        if item.partner not in changed_paths
    )


def log_lines_changed(additions: int, deletions: int, *, as_of: int) -> float:
    """Return the log-scaled PR size feature at the explicit evaluation time."""
    _validate_as_of(as_of)
    return math.log1p(max(0, additions) + max(0, deletions))


def blast_radius(importer_count: int | None, *, as_of: int) -> int | None:
    """Return optional import-graph reach without substituting zero for missing graphs."""
    _validate_as_of(as_of)
    return None if importer_count is None else max(0, importer_count)


def uncovered_added_lines(value: int | None, *, as_of: int) -> int | None:
    """Return optional coverage evidence without substituting zero when unavailable."""
    _validate_as_of(as_of)
    return None if value is None else max(0, value)


def importer_paths(
    connection: sqlite3.Connection, path: str, *, as_of: int, max_depth: int = 2
) -> list[str] | None:
    """Return unique point-in-time importers through ``max_depth`` hops."""
    _validate_as_of(as_of)
    if max_depth < 1:
        raise ValueError("max_depth must be positive")
    table = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'imports'"
    ).fetchone()
    columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(imports)").fetchall()}
    if table is None or "landed_at" not in columns:
        return None
    seen = {path}
    frontier = {path}
    importers: set[str] = set()
    for _depth in range(max_depth):
        if not frontier:
            break
        placeholders = ",".join("?" for _item in frontier)
        rows = connection.execute(
            "SELECT DISTINCT i.path FROM imports i "
            "WHERE i.source_commit = ("
            "  SELECT f.commit_sha FROM file_changes f "
            "  JOIN commits c ON c.sha = f.commit_sha "
            "  WHERE f.path = i.path AND c.landed_at < ? "
            "  ORDER BY c.landed_at DESC, c.sha DESC LIMIT 1"
            ") "
            f"AND i.imported_path IN ({placeholders}) AND i.landed_at < ?",
            (as_of, *sorted(frontier), as_of),
        )
        next_frontier = {str(row[0]) for row in rows}.difference(seen)
        importers.update(next_frontier)
        seen.update(next_frontier)
        frontier = next_frontier
    return sorted(importers)


def pr_features(
    connection: sqlite3.Connection,
    path: str,
    author_email: str,
    changed_paths: set[str],
    additions: int,
    deletions: int,
    *,
    as_of: int,
    uncovered: int | None = None,
    graph_enabled: bool = True,
) -> PRFeatures:
    """Compute all model features for a changed file at an explicit landing boundary."""
    history = history_features(connection, path, author_email, changed_paths, as_of=as_of)
    importers = importer_paths(connection, path, as_of=as_of) if graph_enabled else None
    return PRFeatures(
        defect_density=history.defect_density,
        recent_fix_count=history.recent_fix_count,
        churn_90d=history.churn_90d,
        distinct_authors_12m=history.distinct_authors_12m,
        author_prior_commits=history.author_prior_commits,
        lines_changed=log_lines_changed(additions, deletions, as_of=as_of),
        missing_cochange=history.missing_cochange,
        blast_radius=blast_radius(None if importers is None else len(importers), as_of=as_of),
        uncovered_added_lines=uncovered_added_lines(uncovered, as_of=as_of),
    )


def history_features(
    connection: sqlite3.Connection,
    path: str,
    author_email: str,
    changed_paths: set[str],
    *,
    as_of: int,
) -> HistoryFeatures:
    """Build all history-backed model inputs through the point-in-time query path."""
    _validate_as_of(as_of)
    return HistoryFeatures(
        defect_density=defect_density(connection, path, as_of=as_of),
        recent_fix_count=recent_fix_count(connection, path, as_of=as_of),
        churn_90d=churn_90d(connection, path, as_of=as_of),
        distinct_authors_12m=distinct_authors_12m(connection, path, as_of=as_of),
        author_prior_commits=author_prior_commits(connection, path, author_email, as_of=as_of),
        missing_cochange=missing_cochange_score(connection, path, changed_paths, as_of=as_of),
    )
