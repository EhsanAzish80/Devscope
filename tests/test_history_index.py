"""Integration tests for the local history and SZZ index."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

from click.testing import CliRunner

from devscope.cli import cli
from devscope.index.incremental import RepositoryIndexer
from devscope.szz.filters import is_ignored_line, is_test_path
from devscope.szz.fix_detector import is_fix_message


def git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        text=True,
        capture_output=True,
        check=True,
    )
    return completed.stdout.strip()


def commit(repo: Path, message: str) -> str:
    git(repo, "add", ".")
    git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Devscope Test")
    git(repo, "config", "user.email", "devscope@example.com")
    return repo


def test_szz_records_exact_bug_introduction_and_incremental_update(
    tmp_path: Path, monkeypatch: Any
) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))

    source = repo / "calculator.py"
    source.write_text("def total(a, b):\n    return a + b\n")
    commit(repo, "initial implementation")
    source.write_text("def total(a, b):\n    value = a - b\n    return value\n")
    introduction = commit(repo, "change calculation")
    source.write_text("def total(a, b):\n    value = a - b\n    return value\n\n# note\n")
    commit(repo, "docs: add note")
    (repo / "README.md").write_text("Example\n")
    commit(repo, "document example")
    source.write_text("def total(a, b):\n    value = a + b\n    return value\n\n# note\n")
    fix = commit(repo, "fix calculation regression")

    first = RepositoryIndexer(repo).build()
    assert first.indexed_commits == 5
    assert first.bug_intro_rows == 1
    assert not (repo / ".devscope").exists()

    with sqlite3.connect(first.path) as database:
        row = database.execute("SELECT intro_sha, fix_sha, path, lines FROM bug_intro").fetchone()
    assert row == (introduction, fix, "calculator.py", json.dumps([2]))

    (repo / "helper.py").write_text("VALUE = 1\n")
    commit(repo, "add helper")
    second = RepositoryIndexer(repo).build()
    assert second.indexed_commits == 1
    assert second.total_commits == 6
    assert second.bug_intro_rows == 1


def test_index_rebuilds_after_settings_change(tmp_path: Path, monkeypatch: Any) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    (repo / "main.py").write_text("print('ok')\n")
    commit(repo, "initial")
    first = RepositoryIndexer(repo).build()
    second = RepositoryIndexer(repo, since="10 years ago").build()
    assert not first.rebuilt
    assert second.rebuilt
    assert second.indexed_commits == 1


def test_index_rebuilds_when_commit_window_rolls(tmp_path: Path, monkeypatch: Any) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    (repo / "main.py").write_text("VALUE = 1\n")
    commit(repo, "first")
    first = RepositoryIndexer(repo, max_commits=1).build()
    (repo / "main.py").write_text("VALUE = 2\n")
    second_sha = commit(repo, "second")
    second = RepositoryIndexer(repo, max_commits=1).build()
    assert first.total_commits == 1
    assert second.rebuilt
    assert second.total_commits == 1
    with sqlite3.connect(second.path) as database:
        assert database.execute("SELECT sha FROM commits").fetchone() == (second_sha,)


def test_cli_index_reports_external_database(tmp_path: Path, monkeypatch: Any) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    (repo / "main.py").write_text("print('ok')\n")
    commit(repo, "initial")
    result = CliRunner().invoke(cli, ["index", str(repo)])
    assert result.exit_code == 0, result.output
    assert "1 commits" in result.output
    assert "index.sqlite" in result.output


def test_fix_and_test_classification_avoid_common_false_positives() -> None:
    assert is_fix_message("fix crash in parser")
    assert is_fix_message("Revert formatting cleanup")
    assert not is_fix_message("fix docs typo")
    assert not is_fix_message("add tests only")
    assert is_test_path("tests/parser.py")
    assert is_test_path("src/parser_test.py")
    assert not is_test_path("src/latest.py")
    assert is_ignored_line("# explanation", "parser.py")
    assert not is_ignored_line("#[derive(Debug)]", "parser.rs")


def test_batched_commit_metadata_preserves_multiline_messages(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    (repo / "main.py").write_text("VALUE = 1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "subject", "-m", "body line")
    sha = git(repo, "rev-parse", "HEAD")
    indexer = RepositoryIndexer(repo)
    info = indexer.git.commit_infos([sha])[sha]
    assert info.message == "subject\n\nbody line"
