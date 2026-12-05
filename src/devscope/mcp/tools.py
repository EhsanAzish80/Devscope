"""Compact read-only operations shared by MCP and agent hooks."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from devscope.index.git_reader import GitReader
from devscope.index.incremental import RepositoryIndexer
from devscope.index.store import IndexStore
from devscope.risk.evidence import owners
from devscope.risk.features import churn_90d, cochange_partners, importer_paths, recent_fix_count


class FreshIndex:
    """Update a warm index synchronously and build a cold one in the background."""

    def __init__(self, root: Path) -> None:
        self.root = GitReader(root).root
        self._thread: threading.Thread | None = None
        self._error: str | None = None
        self._lock = threading.Lock()

    def ensure(self, ref: str = "HEAD") -> dict[str, Any]:
        """Return index metadata or a non-blocking cold-build status."""
        with self._lock:
            indexer = RepositoryIndexer(self.root, ref=ref)
            if not indexer.path.exists():
                if self._thread is None or not self._thread.is_alive():
                    self._error = None
                    self._thread = threading.Thread(
                        target=self._cold_build, args=(indexer,), daemon=True
                    )
                    self._thread.start()
                return {
                    "status": "index_building",
                    "summary": "History index is building; retry this tool shortly.",
                    "progress": "started" if self._thread.is_alive() else "finishing",
                }
            if self._thread is not None and self._thread.is_alive():
                return {
                    "status": "index_building",
                    "summary": "History index is building; retry this tool shortly.",
                    "progress": "running",
                }
            if self._error is not None:
                return {"status": "error", "summary": self._error}
            result = indexer.build()
        return {"status": "ready", "path": result.path, "head": result.head}

    def _cold_build(self, indexer: RepositoryIndexer) -> None:
        try:
            indexer.build()
        except Exception as error:  # surfaced on the next tool call
            self._error = str(error)


class DevscopeTools:
    """The six P4 tools bound to one repository root."""

    def __init__(self, root: Path) -> None:
        self.root = GitReader(root).root
        self.git = GitReader(self.root)
        self.index = FreshIndex(self.root)

    def review_changes(self, base: str | None = None, working_tree: bool = False) -> dict[str, Any]:
        target = self._default_base()
        if base is not None and self.git.head(base) != self.git.head(target):
            return {
                "summary": f"Review tools use the repository default base ({target}).",
                "status": "unsupported_base",
                "base": target,
            }
        ready = self.index.ensure(target)
        if ready["status"] != "ready":
            return ready
        if working_tree:
            return self._review_worktree()
        base_sha = self.git.head(target)
        head_sha = self.git.head()
        branch_point = self.git.run(self.root, "merge-base", base_sha, head_sha).strip()
        changed = set(
            filter(
                None,
                self.git.run(
                    self.root, "diff", "--name-only", "-z", f"{branch_point}..{head_sha}"
                ).split("\0"),
            )
        )
        missing = self.missing_partners(changed)
        return {
            "summary": f"Found {len(missing)} missing partners across {len(changed)} changed files.",
            "missing_partners": missing,
            "files": sorted(changed),
            "base": base_sha,
            "head": head_sha,
        }

    def cochange(self, path: str, min_support: int = 3) -> dict[str, Any]:
        ready = self._ensure_base()
        if ready["status"] != "ready":
            return ready
        with IndexStore(ready["path"]) as store:
            as_of = self._as_of(store.connection, ready["head"])
            partners = cochange_partners(
                store.connection, path, as_of=as_of, min_support=min_support
            )[:20]
        return {
            "summary": f"Found {len(partners)} established co-change partners for {path}.",
            "path": path,
            "partners": [
                {
                    "path": item.partner,
                    "confidence": round(item.confidence, 3),
                    "support": item.support,
                    "last_sha": item.last_sha,
                }
                for item in partners
            ],
        }

    def file_risk(self, path: str) -> dict[str, Any]:
        ready = self._ensure_base()
        if ready["status"] != "ready":
            return ready
        with IndexStore(ready["path"]) as store:
            as_of = self._as_of(store.connection, ready["head"])
            fix_count = recent_fix_count(store.connection, path, as_of=as_of)
            churn = churn_90d(store.connection, path, as_of=as_of)
            people = owners(store.connection, path, as_of=as_of)
            fixes = [
                str(row[0])
                for row in store.connection.execute(
                    "SELECT DISTINCT b.fix_sha FROM bug_intro b "
                    "JOIN commits c ON c.sha = b.fix_sha "
                    "WHERE b.path = ? AND c.landed_at < ? "
                    "ORDER BY c.landed_at DESC LIMIT 10",
                    (path, as_of),
                )
            ]
        return {
            "summary": f"History facts for {path}: {fix_count} recent fixes and ~{round(churn)} changed lines.",
            "path": path,
            "recent_fix_count": fix_count,
            "fix_shas": fixes,
            "churn_90d": round(churn, 1),
            "owners": people,
        }

    def fix_history(self, path: str, limit: int = 10) -> dict[str, Any]:
        ready = self._ensure_base()
        if ready["status"] != "ready":
            return ready
        with IndexStore(ready["path"]) as store:
            as_of = self._as_of(store.connection, ready["head"])
            rows = store.connection.execute(
                "SELECT DISTINCT b.fix_sha, c.landed_at, c.message, b.lines "
                "FROM bug_intro b JOIN commits c ON c.sha = b.fix_sha "
                "WHERE b.path = ? AND c.landed_at < ? "
                "ORDER BY c.landed_at DESC LIMIT ?",
                (path, as_of, max(1, min(limit, 50))),
            ).fetchall()
        fixes = [
            {
                "sha": str(row[0]),
                "landed_at": int(row[1]),
                "message": str(row[2]).splitlines()[0],
                "lines": json.loads(str(row[3])),
            }
            for row in rows
        ]
        return {"summary": f"Found {len(fixes)} traced fixes for {path}.", "path": path, "fixes": fixes}

    def owners(self, path: str) -> dict[str, Any]:
        ready = self._ensure_base()
        if ready["status"] != "ready":
            return ready
        with IndexStore(ready["path"]) as store:
            as_of = self._as_of(store.connection, ready["head"])
            people = owners(store.connection, path, as_of=as_of)
        return {"summary": f"Found {len(people)} recent owners for {path}.", "path": path, "owners": people}

    def blast_radius(self, path: str) -> dict[str, Any]:
        ready = self._ensure_base()
        if ready["status"] != "ready":
            return ready
        with IndexStore(ready["path"]) as store:
            as_of = self._as_of(store.connection, ready["head"])
            importers = importer_paths(store.connection, path, as_of=as_of)
        if importers is None:
            return {
                "summary": "Import graph is unavailable; install the devscope graph extra.",
                "path": path,
                "available": False,
            }
        return {
            "summary": f"Found {len(importers)} importers within depth 2 for {path}.",
            "path": path,
            "available": True,
            "importers": importers[:50],
        }

    def _review_worktree(self) -> dict[str, Any]:
        changed = self.working_tree_paths()
        findings = self.missing_partners(changed)
        return {
            "summary": f"Checked {len(changed)} working-tree files; found {len(findings)} missing partners.",
            "working_tree": True,
            "missing_partners": findings,
        }

    def working_tree_paths(self) -> set[str]:
        """Return tracked and untracked working-tree changes relative to HEAD."""
        tracked = self.git.run(self.root, "diff", "HEAD", "--name-only", "-z").split("\0")
        untracked = self.git.run(
            self.root, "ls-files", "--others", "--exclude-standard", "-z"
        ).split("\0")
        return {path for path in (*tracked, *untracked) if path}

    def missing_partners(self, changed: set[str]) -> list[dict[str, Any]]:
        ready = self._ensure_base()
        if ready["status"] != "ready":
            return []
        findings: list[dict[str, Any]] = []
        with IndexStore(ready["path"]) as store:
            as_of = self._as_of(store.connection, ready["head"])
            for path in sorted(changed):
                for partner in cochange_partners(
                    store.connection,
                    path,
                    as_of=as_of,
                    min_support=3,
                    min_confidence=0.5,
                ):
                    if partner.partner not in changed:
                        findings.append(
                            {
                                "path": path,
                                "partner": partner.partner,
                                "confidence": round(partner.confidence, 3),
                                "support": partner.support,
                            }
                        )
        return findings[:20]

    def _ensure_base(self) -> dict[str, Any]:
        return self.index.ensure(self._default_base())

    def _default_base(self) -> str:
        for ref in ("origin/HEAD", "origin/main", "origin/master", "main", "master"):
            try:
                self.git.head(ref)
                return ref
            except RuntimeError:
                continue
        return "HEAD"

    @staticmethod
    def _as_of(connection: sqlite3.Connection, head: str) -> int:
        row = connection.execute("SELECT landed_at FROM commits WHERE sha = ?", (head,)).fetchone()
        if row is None:
            raise ValueError("HEAD is outside the indexed history window")
        return int(row[0]) + 1
