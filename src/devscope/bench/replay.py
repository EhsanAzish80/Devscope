"""Point-in-time replay dataset construction for the P3 backtest."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from devscope.index.git_reader import FileChange, GitReader
from devscope.index.store import IndexStore
from devscope.risk.features import pr_features
from devscope.szz.filters import is_source_path

DAY = 86_400
TRAIN_DAYS = 548
EVAL_DAYS = 183
LABEL_DAYS = 365
HISTORY_DAYS = 3 * 365
PR_NUMBER = re.compile(r"(?:\(|\s)#(\d+)(?:\)|\s|$)")
REPLAY_SCHEMA_VERSION = 2


@dataclass(frozen=True)
class ReplayUnit:
    sha: str
    members: tuple[str, ...]
    base: str
    landed_at: int
    author_email: str


@dataclass(frozen=True)
class ReplayRow:
    repo: str
    unit: str
    landed_at: int
    path: str
    additions: int
    deletions: int
    features: dict[str, float | int | None]
    bug_lines: int
    holdout: bool
    split: str


def replay_repository(
    repo_name: str,
    root: Path,
    pinned_sha: str,
    index_path: Path,
    *,
    holdout: bool,
) -> list[ReplayRow]:
    """Build training and evaluation rows using only features before each unit lands."""
    git = GitReader(root)
    if git.head(pinned_sha) != pinned_sha:
        raise ValueError(f"{repo_name}: pinned SHA does not resolve exactly")
    with IndexStore(index_path) as store:
        pinned = store.connection.execute(
            "SELECT landed_at FROM commits WHERE sha = ?", (pinned_sha,)
        ).fetchone()
        if pinned is None:
            raise ValueError(f"{repo_name}: pinned SHA is absent from the index")
        cutoff = int(pinned[0]) - TRAIN_DAYS * DAY
        evaluation_end = cutoff + EVAL_DAYS * DAY
        replay_start = cutoff - TRAIN_DAYS * DAY
        required_start = replay_start - HISTORY_DAYS * DAY
        indexed = {
            str(row[0]): int(row[1])
            for row in store.connection.execute("SELECT sha, landed_at FROM commits")
        }
        required_revisions = set(
            git.run(
                git.root,
                "rev-list",
                "--topo-order",
                f"--since-as-filter=@{required_start}",
                pinned_sha,
            ).splitlines()
        )
        if not required_revisions.issubset(indexed):
            raise ValueError(
                f"{repo_name}: index does not cover the replay window plus history warm-up"
            )
        units = replay_units(git, pinned_sha, store.connection, indexed=indexed)
        rows: list[ReplayRow] = []
        for unit in units:
            split = "train" if unit.landed_at < cutoff else "evaluation"
            if split == "evaluation" and unit.landed_at >= evaluation_end:
                continue
            if split == "train" and unit.landed_at < replay_start:
                continue
            rows.extend(_unit_rows(repo_name, git, store.connection, unit, holdout, split))
        return rows


def replay_units(
    git: GitReader,
    pinned_sha: str,
    connection: sqlite3.Connection,
    *,
    indexed: dict[str, int] | None = None,
) -> list[ReplayUnit]:
    """Return merge units plus rebase groups from first-parent history."""
    revisions = list(
        reversed(git.run(git.root, "rev-list", "--first-parent", pinned_sha).splitlines())
    )
    if indexed is None:
        indexed = {
            str(row[0]): int(row[1])
            for row in connection.execute("SELECT sha, landed_at FROM commits")
        }
    revisions = [sha for sha in revisions if sha in indexed]
    infos = git.commit_infos(revisions)
    result: list[ReplayUnit] = []
    offset = 0
    while offset < len(revisions):
        sha = revisions[offset]
        info = infos[sha]
        if not info.parents:
            offset += 1
            continue
        group = [sha]
        number = _pr_number(info.message)
        if len(info.parents) == 1 and number:
            while offset + len(group) < len(revisions):
                candidate = revisions[offset + len(group)]
                candidate_info = infos[candidate]
                if len(candidate_info.parents) != 1 or _pr_number(candidate_info.message) != number:
                    break
                group.append(candidate)
        head = group[-1]
        head_info = infos[head]
        base = infos[group[0]].parents[0]
        members = tuple(group)
        if len(info.parents) > 1:
            members = (sha,) + tuple(
                revision
                for revision in git.run(git.root, "rev-list", f"^{info.parents[0]}", sha).splitlines()
                if revision != sha
            )
        result.append(
            ReplayUnit(head, members or (head,), base, indexed[head], head_info.author_email)
        )
        offset += len(group)
    return result


def _unit_rows(
    repo_name: str,
    git: GitReader,
    connection: sqlite3.Connection,
    unit: ReplayUnit,
    holdout: bool,
    split: str,
) -> list[ReplayRow]:
    changes = [change for change in _changes_between(git, unit.base, unit.sha) if is_source_path(change.path)]
    if not changes:
        return []
    changed_paths = {change.path for change in changes}
    labels = _ground_truth(connection, unit)
    rows: list[ReplayRow] = []
    for change in changes:
        feature = pr_features(
            connection,
            change.path,
            unit.author_email,
            changed_paths,
            change.additions,
            change.deletions,
            as_of=unit.landed_at,
            graph_enabled=True,
        )
        rows.append(
            ReplayRow(
                repo_name,
                unit.sha,
                unit.landed_at,
                change.path,
                change.additions,
                change.deletions,
                asdict(feature),
                labels.get(change.path, 0),
                holdout,
                split,
            )
        )
    return rows


def _ground_truth(connection: sqlite3.Connection, unit: ReplayUnit) -> dict[str, int]:
    placeholders = ",".join("?" for _ in unit.members)
    rows = connection.execute(
        "SELECT b.intro_path, b.lines FROM bug_intro b "
        "JOIN commits c ON c.sha = b.fix_sha WHERE b.intro_sha IN ("
        + placeholders
        + ") AND c.landed_at > ? AND c.landed_at <= ?",
        (*unit.members, unit.landed_at, unit.landed_at + LABEL_DAYS * DAY),
    )
    result: dict[str, int] = {}
    for path, lines in rows:
        result[str(path)] = result.get(str(path), 0) + len(json.loads(str(lines)))
    return result


def _changes_between(git: GitReader, base: str, head: str) -> list[FileChange]:
    raw = git.run(git.root, "diff", "-M", "--numstat", "-z", base, head)
    return git._parse_changes(raw)  # noqa: SLF001 - one canonical parser for Git numstat


def _pr_number(message: str) -> str | None:
    subject = message.splitlines()[0] if message else ""
    match = PR_NUMBER.search(subject)
    return match.group(1) if match else None


def write_rows(path: Path, rows: list[ReplayRow], metadata: dict[str, Any]) -> None:
    """Atomically persist one resumable repository replay shard."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        stream.write(json.dumps({"metadata": metadata}, sort_keys=True) + "\n")
        for row in rows:
            stream.write(json.dumps(asdict(row), sort_keys=True) + "\n")
    temporary.replace(path)


def read_rows(path: Path) -> tuple[dict[str, Any], list[ReplayRow]]:
    """Load a replay shard and its pinned metadata."""
    lines = path.read_text(encoding="utf-8").splitlines()
    metadata = dict(json.loads(lines[0])["metadata"])
    return metadata, [ReplayRow(**json.loads(line)) for line in lines[1:]]
