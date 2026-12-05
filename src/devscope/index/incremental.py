"""Incremental Git history indexing and local SZZ extraction."""

import json
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from devscope.graph.imports import graph_available, import_edges
from devscope.index.git_reader import CommitInfo, FileChange, GitReader
from devscope.index.store import IndexStore, cache_path
from devscope.szz.blame import added_lines, parse_blame, removed_ranges
from devscope.szz.filters import is_ignored_line, is_source_path, is_test_path
from devscope.szz.fix_detector import is_fix_message

DEFAULT_SINCE = "3 years ago"
DEFAULT_MAX_COMMITS = 5_000
ENGINE_VERSION = 6
MAX_FIX_FILES = 50
MAX_FIX_LINES = 5_000


@dataclass(frozen=True)
class IndexResult:
    path: Path
    head: str
    indexed_commits: int
    total_commits: int
    bug_intro_rows: int
    rebuilt: bool


@dataclass(frozen=True)
class _SzzJob:
    root: Path
    fix_sha: str
    parent: str
    fix_ts: int
    change: FileChange


@dataclass(frozen=True)
class _SzzEvidence:
    intro_sha: str
    fix_sha: str
    path: str
    intro_path: str
    line: int
    fix_ts: int


def _run_szz_job(job: _SzzJob) -> list[_SzzEvidence]:
    """Extract SZZ evidence for one fixed file in an isolated worker."""
    git = GitReader(job.root)
    old_path = job.change.old_path or job.change.path
    diff = git.diff(job.parent, job.fix_sha, [old_path, job.change.path])
    moved_code = added_lines(diff)
    parent_lines = git.text(job.parent, old_path)
    evidence: list[_SzzEvidence] = []
    ranges = removed_ranges(diff)
    if not ranges:
        return []
    for blamed in parse_blame(git.blame(job.parent, old_path, ranges), old_path):
        content = (
            parent_lines[blamed.original_line - 1]
            if blamed.original_line <= len(parent_lines)
            else ""
        )
        if (
            is_ignored_line(content, old_path)
            or content.strip() in moved_code
            or blamed.sha.startswith("0000000")
        ):
            continue
        evidence.append(
            _SzzEvidence(
                blamed.sha,
                job.fix_sha,
                job.change.path,
                blamed.path,
                blamed.original_line,
                job.fix_ts,
            )
        )
    return evidence


class RepositoryIndexer:
    """Maintain the repository's external, transactional evidence index."""

    def __init__(
        self,
        path: Path,
        *,
        since: Optional[str] = None,
        max_commits: int = DEFAULT_MAX_COMMITS,
        max_workers: Optional[int] = None,
        ref: str = "HEAD",
    ) -> None:
        self.git = GitReader(path)
        self.since = since or DEFAULT_SINCE
        self.max_commits = max_commits
        self.max_workers = max_workers or min(8, os.cpu_count() or 1)
        self.ref = ref
        self.path = cache_path(self.git.common_dir)
        self._commit_infos: dict[str, CommitInfo] = {}
        self._changes: dict[str, list[FileChange]] = {}
        self._landed_at: dict[str, int] = {}
        self._szz_jobs: list[_SzzJob] = []

    def build(self, *, rebuild: bool = False) -> IndexResult:
        head = self.git.head(self.ref)
        revisions = self.git.revisions(since=self.since, max_count=self.max_commits, ref=self.ref)
        settings = json.dumps(
            {"since": self.since, "max_commits": self.max_commits}, sort_keys=True
        )
        with IndexStore(self.path) as store:
            previous_head = store.get_meta("head")
            stored_engine_version = store.get_meta("engine_version")
            graph_state = "1" if graph_available() else "0"
            needs_rebuild = (
                rebuild
                or stored_engine_version != str(ENGINE_VERSION)
                or store.get_meta("graph_enabled") != graph_state
            )
            if previous_head and not self.git.is_ancestor(previous_head, head):
                needs_rebuild = True
            existing = {str(row[0]) for row in store.rows("SELECT sha FROM commits")}
            try:
                store.connection.execute("BEGIN")
                if needs_rebuild:
                    store.clear()
                    existing.clear()
                else:
                    stale = existing.difference(revisions)
                    store.prune_commits(stale)
                    existing.difference_update(stale)
                pending = [revision for revision in revisions if revision not in existing]
                self._commit_infos = self.git.commit_infos(pending)
                self._changes = self.git.changes_many(pending)
                self._landed_at = self.git.landed_at_pending(pending, self._commit_infos, self.ref)
                self._szz_jobs = []
                for sha in pending:
                    self._index_commit(store, sha)
                self._index_imports(store, pending)
                self._flush_szz(store)
                self._rebuild_cochange(store)
                store.set_meta("head", head)
                store.set_meta("settings", settings)
                store.set_meta("engine_version", str(ENGINE_VERSION))
                store.set_meta("graph_enabled", graph_state)
                store.connection.commit()
            except Exception:
                store.connection.rollback()
                raise
            total = int(store.connection.execute("SELECT COUNT(*) FROM commits").fetchone()[0])
            bug_rows = int(store.connection.execute("SELECT COUNT(*) FROM bug_intro").fetchone()[0])
        return IndexResult(self.path, head, len(pending), total, bug_rows, needs_rebuild)

    def _index_commit(self, store: IndexStore, sha: str) -> None:
        info = self._commit_infos.get(sha) or self.git.commit_info(sha)
        changes = self._changes[sha] if sha in self._changes else self.git.changes(sha)
        additions = sum(change.additions for change in changes)
        deletions = sum(change.deletions for change in changes)
        fix = is_fix_message(info.message)
        store.connection.execute(
            "INSERT INTO commits "
            "(sha, authored_at, committed_at, landed_at, author_name, author_email, message, "
            "is_fix, is_merge, files_changed, additions, deletions, parents) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sha,
                info.authored_at,
                info.committed_at,
                self._landed_at[sha],
                info.author_name,
                info.author_email,
                info.message,
                int(fix),
                int(len(info.parents) > 1),
                len(changes),
                additions,
                deletions,
                json.dumps(info.parents),
            ),
        )
        for change in changes:
            store.connection.execute(
                "INSERT INTO file_changes VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    sha,
                    change.path,
                    change.old_path,
                    change.additions,
                    change.deletions,
                    int(is_source_path(change.path)),
                    int(is_test_path(change.path)),
                ),
            )
        if (
            fix
            and len(info.parents) == 1
            and len(changes) <= MAX_FIX_FILES
            and additions + deletions <= MAX_FIX_LINES
        ):
            self._szz_jobs.extend(
                _SzzJob(self.git.root, sha, info.parents[0], info.committed_at, change)
                for change in changes
                if change.deletions and is_source_path(change.old_path or change.path)
            )

    def _flush_szz(self, store: IndexStore) -> None:
        if not self._szz_jobs:
            return
        if self.max_workers == 1:
            batches = [_run_szz_job(job) for job in self._szz_jobs]
        else:
            with ProcessPoolExecutor(
                max_workers=self.max_workers,
                mp_context=multiprocessing.get_context("spawn"),
            ) as executor:
                batches = list(executor.map(_run_szz_job, self._szz_jobs, chunksize=4))
        evidence = [item for batch in batches for item in batch]
        intro_metadata = {
            str(row[0]): (int(row[1]), int(row[2]))
            for row in store.rows("SELECT sha, committed_at, files_changed FROM commits")
        }
        missing = sorted({item.intro_sha for item in evidence}.difference(intro_metadata))
        missing_infos = self.git.commit_infos(missing)
        missing_changes = self.git.changes_many(missing)
        for sha, info in missing_infos.items():
            changes = missing_changes[sha] if sha in missing_changes else self.git.changes(sha)
            intro_metadata[sha] = (info.committed_at, len(changes))

        evidence = [item for item in evidence if intro_metadata[item.intro_sha][1] <= MAX_FIX_FILES]

        grouped: dict[tuple[str, str, str, str, int], list[int]] = {}
        for item in evidence:
            key = (item.intro_sha, item.fix_sha, item.path, item.intro_path, item.fix_ts)
            grouped.setdefault(key, []).append(item.line)
        store.connection.executemany(
            "INSERT OR IGNORE INTO bug_intro VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    intro_sha,
                    fix_sha,
                    path,
                    intro_path,
                    json.dumps(sorted(set(lines))),
                    intro_metadata[intro_sha][0],
                    fix_ts,
                )
                for (intro_sha, fix_sha, path, intro_path, fix_ts), lines in grouped.items()
            ),
        )

    def _index_imports(self, store: IndexStore, pending: list[str]) -> None:
        """Store optional syntax-tree imports for the source snapshot of each commit."""
        if not pending or not graph_available():
            return
        known_paths = {
            str(row[0])
            for row in store.rows("SELECT DISTINCT path FROM file_changes WHERE is_source = 1")
        }
        for sha in pending:
            landed_at = self._landed_at[sha]
            for change in self._changes.get(sha, []):
                if not is_source_path(change.path):
                    continue
                source = "\n".join(self.git.text(sha, change.path))
                edges = import_edges(change.path, source, known_paths)
                store.connection.executemany(
                    "INSERT OR IGNORE INTO imports VALUES (?, ?, ?, ?)",
                    ((change.path, target, sha, landed_at) for target in edges),
                )

    @staticmethod
    def _rebuild_cochange(store: IndexStore) -> None:
        store.connection.execute("DELETE FROM cochange")
        file_counts = {
            str(row[0]): int(row[1])
            for row in store.rows(
                "SELECT path, COUNT(*) FROM file_changes WHERE is_source = 1 GROUP BY path"
            )
        }
        pairs: dict[tuple[str, str], tuple[int, str]] = {}
        commits = store.rows(
            "SELECT f.commit_sha FROM file_changes f JOIN commits c ON c.sha = f.commit_sha "
            "GROUP BY f.commit_sha HAVING COUNT(*) <= 30 ORDER BY c.landed_at, f.commit_sha"
        )
        for commit in commits:
            paths = [
                str(row[0])
                for row in store.rows(
                    "SELECT path FROM file_changes WHERE commit_sha = ? AND is_source = 1 ORDER BY path",
                    (commit[0],),
                )
            ]
            for path in paths:
                for partner in paths:
                    if path != partner:
                        support, _ = pairs.get((path, partner), (0, ""))
                        pairs[(path, partner)] = (support + 1, str(commit[0]))
        store.connection.executemany(
            "INSERT INTO cochange(path, partner, support, confidence, last_sha) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                (path, partner, support, support / file_counts[path], last_sha)
                for (path, partner), (support, last_sha) in pairs.items()
            ),
        )
