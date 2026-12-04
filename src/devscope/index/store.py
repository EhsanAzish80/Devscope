"""Versioned SQLite storage for the local history index."""

import hashlib
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Optional

from platformdirs import user_cache_path

SCHEMA_VERSION = 4


def cache_path(common_git_dir: Path) -> Path:
    """Return a stable external cache path for a repository."""
    digest = hashlib.sha256(str(common_git_dir).encode()).hexdigest()[:20]
    override = os.environ.get("DEVSCOPE_CACHE_DIR")
    base = Path(override) if override else user_cache_path("devscope")
    return base / digest / "index.sqlite"


class IndexStore:
    """Own the SQLite connection and schema lifecycle."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA busy_timeout=5000")
        self._migrate()

    def __enter__(self) -> "IndexStore":
        return self

    def __exit__(self, *_args: object) -> None:
        self.connection.close()

    def _migrate(self) -> None:
        version = int(self.connection.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            raise RuntimeError("This index was created by a newer Devscope version")
        if version == 0:
            self.connection.executescript(
                """
                CREATE TABLE commits (
                    sha TEXT PRIMARY KEY, authored_at INTEGER NOT NULL,
                    committed_at INTEGER NOT NULL, landed_at INTEGER NOT NULL,
                    author_name TEXT NOT NULL,
                    author_email TEXT NOT NULL, message TEXT NOT NULL,
                    is_fix INTEGER NOT NULL, is_merge INTEGER NOT NULL,
                    files_changed INTEGER NOT NULL, additions INTEGER NOT NULL,
                    deletions INTEGER NOT NULL, parents TEXT NOT NULL
                );
                CREATE TABLE file_changes (
                    commit_sha TEXT NOT NULL REFERENCES commits(sha) ON DELETE CASCADE,
                    path TEXT NOT NULL, old_path TEXT, additions INTEGER NOT NULL,
                    deletions INTEGER NOT NULL, is_source INTEGER NOT NULL,
                    is_test INTEGER NOT NULL,
                    PRIMARY KEY (commit_sha, path)
                );
                CREATE TABLE bug_intro (
                    intro_sha TEXT NOT NULL, fix_sha TEXT NOT NULL,
                    path TEXT NOT NULL, intro_path TEXT NOT NULL,
                    lines TEXT NOT NULL, intro_ts INTEGER NOT NULL, fix_ts INTEGER NOT NULL,
                    PRIMARY KEY (intro_sha, fix_sha, path, lines)
                );
                CREATE TABLE cochange (
                    path TEXT NOT NULL, partner TEXT NOT NULL,
                    support INTEGER NOT NULL, confidence REAL NOT NULL,
                    last_sha TEXT NOT NULL,
                    PRIMARY KEY (path, partner)
                );
                CREATE TABLE imports (
                    path TEXT NOT NULL, imported_path TEXT NOT NULL,
                    source_commit TEXT NOT NULL, landed_at INTEGER NOT NULL,
                    PRIMARY KEY (path, imported_path, source_commit)
                );
                CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE INDEX bug_intro_path_idx ON bug_intro(path);
                CREATE INDEX file_changes_path_idx ON file_changes(path);
                CREATE INDEX imports_target_landed_idx ON imports(imported_path, landed_at);
                PRAGMA user_version = 4;
                """
            )
            self.connection.commit()
        elif version == 1:
            self.connection.executescript(
                """
                ALTER TABLE commits ADD COLUMN parents TEXT NOT NULL DEFAULT '[]';
                ALTER TABLE cochange ADD COLUMN last_sha TEXT NOT NULL DEFAULT '';
                ALTER TABLE commits ADD COLUMN landed_at INTEGER NOT NULL DEFAULT 0;
                DROP TABLE imports;
                CREATE TABLE imports (
                    path TEXT NOT NULL, imported_path TEXT NOT NULL,
                    source_commit TEXT NOT NULL, landed_at INTEGER NOT NULL,
                    PRIMARY KEY (path, imported_path, source_commit)
                );
                CREATE INDEX imports_target_landed_idx ON imports(imported_path, landed_at);
                PRAGMA user_version = 4;
                """
            )
            self.connection.commit()
        elif version == 2:
            self.connection.executescript(
                """
                ALTER TABLE commits ADD COLUMN landed_at INTEGER NOT NULL DEFAULT 0;
                DROP TABLE imports;
                CREATE TABLE imports (
                    path TEXT NOT NULL, imported_path TEXT NOT NULL,
                    source_commit TEXT NOT NULL, landed_at INTEGER NOT NULL,
                    PRIMARY KEY (path, imported_path, source_commit)
                );
                CREATE INDEX imports_target_landed_idx ON imports(imported_path, landed_at);
                PRAGMA user_version = 4;
                """
            )
            self.connection.commit()
        elif version == 3:
            self.connection.executescript(
                """
                DROP TABLE imports;
                CREATE TABLE imports (
                    path TEXT NOT NULL, imported_path TEXT NOT NULL,
                    source_commit TEXT NOT NULL, landed_at INTEGER NOT NULL,
                    PRIMARY KEY (path, imported_path, source_commit)
                );
                CREATE INDEX imports_target_landed_idx ON imports(imported_path, landed_at);
                PRAGMA user_version = 4;
                """
            )
            self.connection.commit()

    def clear(self) -> None:
        """Clear indexed data while retaining the schema."""
        for table in ("bug_intro", "cochange", "imports", "file_changes", "commits", "meta"):
            self.connection.execute(f"DELETE FROM {table}")

    def prune_commits(self, shas: set[str]) -> None:
        """Remove commits that aged out of the selected history window."""
        if not shas:
            return
        values = [(sha,) for sha in shas]
        self.connection.executemany("DELETE FROM bug_intro WHERE fix_sha = ?", values)
        self.connection.executemany("DELETE FROM file_changes WHERE commit_sha = ?", values)
        self.connection.executemany("DELETE FROM commits WHERE sha = ?", values)
        self.connection.executemany("DELETE FROM imports WHERE source_commit = ?", values)

    def get_meta(self, key: str) -> Optional[str]:
        row = self.connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row[0])

    def set_meta(self, key: str, value: str) -> None:
        self.connection.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    def rows(self, sql: str, values: tuple[object, ...] = ()) -> Iterator[sqlite3.Row]:
        """Yield rows for tests and downstream feature readers."""
        yield from self.connection.execute(sql, values)
