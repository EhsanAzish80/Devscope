"""Compact read-only operations shared by MCP and agent hooks."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from devscope.graph.imports import graph_available
from devscope.index.git_reader import GitReader
from devscope.index.incremental import RepositoryIndexer
from devscope.index.store import IndexStore
from devscope.review import review_repository
from devscope.risk.evidence import build_evidence, owners
from devscope.risk.features import cochange_partners, importer_paths, pr_features
from devscope.risk.model import RiskModel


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

    def review_changes(self, base: str | None = None, staged: bool = False) -> dict[str, Any]:
        target = base or self._default_base()
        ready = self.index.ensure(target)
        if ready["status"] != "ready":
            return ready
        if staged:
            return self._review_staged()
        report = review_repository(self.root, target)
        files = [
            {
                "path": item["path"],
                "risk": item["risk"],
                "rank": item["rank"],
                "evidence": item["evidence"],
            }
            for item in report["risk_files"][:10]
        ]
        return {
            "summary": f"Ranked {len(report['risk_files'])} changed source files against {target}.",
            "base": report["base_commit"],
            "head": report["head_commit"],
            "files": files,
        }

    def cochange(self, path: str, min_support: int = 3) -> dict[str, Any]:
        ready = self.index.ensure()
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
        ready = self.index.ensure()
        if ready["status"] != "ready":
            return ready
        info = self.git.commit_info(ready["head"])
        with IndexStore(ready["path"]) as store:
            as_of = self._as_of(store.connection, ready["head"])
            features = pr_features(
                store.connection,
                path,
                info.author_email,
                {path},
                0,
                0,
                as_of=as_of,
                graph_enabled=graph_available(),
            )
            scored = RiskModel().score(features)
            evidence = build_evidence(
                store.connection, path, features, scored, {path}, as_of=as_of, rank=1
            )
        return {"summary": f"{path} has risk {evidence['risk']:.2f}.", **evidence}

    def fix_history(self, path: str, limit: int = 10) -> dict[str, Any]:
        ready = self.index.ensure()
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
        ready = self.index.ensure()
        if ready["status"] != "ready":
            return ready
        with IndexStore(ready["path"]) as store:
            as_of = self._as_of(store.connection, ready["head"])
            people = owners(store.connection, path, as_of=as_of)
        return {"summary": f"Found {len(people)} recent owners for {path}.", "path": path, "owners": people}

    def blast_radius(self, path: str) -> dict[str, Any]:
        ready = self.index.ensure()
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

    def _review_staged(self) -> dict[str, Any]:
        paths = self.git.run(self.root, "diff", "--cached", "--name-only", "-z").split("\0")
        changed = {path for path in paths if path}
        findings = self.missing_partners(changed)
        return {
            "summary": f"Checked {len(changed)} staged files; found {len(findings)} missing partners.",
            "staged": True,
            "missing_partners": findings,
        }

    def missing_partners(self, changed: set[str]) -> list[dict[str, Any]]:
        ready = self.index.ensure()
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
