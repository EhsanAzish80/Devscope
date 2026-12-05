"""Integration tests for the local history and SZZ index."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from devscope.cli import cli
from devscope.index.git_reader import GitError, GitReader
from devscope.index.incremental import ENGINE_VERSION, RepositoryIndexer
from devscope.risk.features import cochange_partners, defect_density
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


def test_index_resizes_after_settings_change_without_rebuild(
    tmp_path: Path, monkeypatch: Any
) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    (repo / "main.py").write_text("print('ok')\n")
    commit(repo, "initial")
    first = RepositoryIndexer(repo).build()
    second = RepositoryIndexer(repo, since="10 years ago").build()
    assert first.rebuilt
    assert not second.rebuilt
    assert second.indexed_commits == 0


def test_index_prunes_rolling_window_without_rebuild(tmp_path: Path, monkeypatch: Any) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    source = repo / "main.py"
    source.write_text("VALUE = 'wrong'\n")
    outgoing = commit(repo, "introduce calculation")
    source.write_text("VALUE = 'right'\n")
    commit(repo, "fix calculation bug")
    for number in range(38):
        (repo / "counter.py").write_text(f"VALUE = {number}\n")
        commit(repo, f"update counter {number}")

    first = RepositoryIndexer(repo, max_commits=40, max_workers=1).build()
    assert first.total_commits == 40
    assert first.bug_intro_rows == 1

    (repo / "counter.py").write_text("VALUE = 38\n")
    incoming = commit(repo, "update counter 38")
    second = RepositoryIndexer(repo, max_commits=40, max_workers=1).build()
    assert not second.rebuilt
    assert second.indexed_commits == 1
    assert second.total_commits == 40
    assert second.bug_intro_rows == 1
    with sqlite3.connect(second.path) as database:
        assert database.execute(
            "SELECT COUNT(*) FROM file_changes WHERE commit_sha = ?", (outgoing,)
        ).fetchone() == (0,)
        assert database.execute(
            "SELECT COUNT(*) FROM commits WHERE sha = ?", (incoming,)
        ).fetchone() == (1,)


def test_history_rewrite_still_rebuilds(tmp_path: Path, monkeypatch: Any) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    source = repo / "main.py"
    source.write_text("VALUE = 1\n")
    commit(repo, "initial")
    first = RepositoryIndexer(repo).build()
    source.write_text("VALUE = 2\n")
    git(repo, "add", ".")
    git(repo, "commit", "--amend", "-m", "rewritten")
    second = RepositoryIndexer(repo).build()
    assert first.rebuilt
    assert second.rebuilt
    assert second.indexed_commits == 1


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
    assert is_fix_message("Fixed crash in parser\n\nUpdated docs and tests.")
    assert is_test_path("tests/parser.py")
    assert is_test_path("src/parser_test.py")
    assert not is_test_path("src/latest.py")
    assert is_ignored_line("# explanation", "parser.py")
    assert not is_ignored_line("#[derive(Debug)]", "parser.rs")
    assert is_ignored_line("}", "parser.rs")
    assert is_ignored_line(")", "parser.swift")
    assert is_ignored_line("end", "parser.rb")


def test_batched_commit_metadata_preserves_multiline_messages(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    (repo / "main.py").write_text("VALUE = 1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "subject", "-m", "body line")
    sha = git(repo, "rev-parse", "HEAD")
    indexer = RepositoryIndexer(repo)
    info = indexer.git.commit_infos([sha])[sha]
    assert info.message == "subject\n\nbody line"
    changes = indexer.git.changes_many([sha])[sha]
    assert [(change.path, change.additions, change.deletions) for change in changes] == [
        ("main.py", 1, 0)
    ]


def test_blame_batches_ranges_and_uses_ignore_revs_file(tmp_path: Path, monkeypatch: Any) -> None:
    (tmp_path / ".git-blame-ignore-revs").write_text("deadbeef\n")
    reader = GitReader.__new__(GitReader)
    reader.root = tmp_path
    calls: list[tuple[str, ...]] = []

    def fake_run(_cwd: Path, *args: str, input_text: str | None = None) -> str:
        assert input_text is None
        calls.append(args)
        return ""

    monkeypatch.setattr(reader, "run", fake_run)
    reader.blame("parent", "source.py", [(2, 3), (8, 8)])
    assert len(calls) == 1
    assert "--ignore-revs-file=.git-blame-ignore-revs" in calls[0]
    assert "-L2,3" in calls[0]
    assert "-L8,8" in calls[0]


def test_blame_retries_without_invalid_ignore_revs_file(tmp_path: Path, monkeypatch: Any) -> None:
    (tmp_path / ".git-blame-ignore-revs").write_text("not-a-revision\n")
    reader = GitReader.__new__(GitReader)
    reader.root = tmp_path
    calls: list[tuple[str, ...]] = []

    def fake_run(_cwd: Path, *args: str, input_text: str | None = None) -> str:
        assert input_text is None
        calls.append(args)
        if "--ignore-revs-file=.git-blame-ignore-revs" in args:
            raise GitError("invalid ignore revision")
        return "fallback"

    monkeypatch.setattr(reader, "run", fake_run)
    assert reader.blame("parent", "source.py", [(2, 3)]) == "fallback"
    assert len(calls) == 2
    assert "--ignore-revs-file=.git-blame-ignore-revs" in calls[0]
    assert "--ignore-revs-file=.git-blame-ignore-revs" not in calls[1]


def test_blame_ignore_revs_skips_formatter_commit(tmp_path: Path, monkeypatch: Any) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    source = repo / "main.py"
    source.write_text('VALUE = "wrong"\n')
    introduction = commit(repo, "introduce value")
    source.write_text("VALUE = 'wrong'\n")
    formatter = commit(repo, "apply black formatting")
    (repo / ".git-blame-ignore-revs").write_text(f"{formatter}\n")
    commit(repo, "configure blame")
    source.write_text("VALUE = 'right'\n")
    commit(repo, "fix wrong value bug")

    result = RepositoryIndexer(repo, max_workers=1).build()
    with sqlite3.connect(result.path) as database:
        rows = database.execute("SELECT intro_sha FROM bug_intro").fetchall()
    assert rows == [(introduction,)]


def test_mass_change_intro_commit_is_excluded(tmp_path: Path, monkeypatch: Any) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    for number in range(51):
        (repo / f"module_{number}.py").write_text("VALUE = 'right'\n")
    commit(repo, "initial modules")
    for number in range(51):
        value = "wrong" if number == 0 else "right"
        (repo / f"module_{number}.py").write_text(f"VALUE = '{value}'\nNOTE = {number}\n")
    commit(repo, "bulk source migration")
    (repo / "module_0.py").write_text("VALUE = 'right'\nNOTE = 0\n")
    commit(repo, "fix migrated value bug")

    result = RepositoryIndexer(repo, max_workers=1).build()
    assert result.bug_intro_rows == 0
    as_of = int(git(repo, "show", "-s", "--format=%ct", "HEAD")) + 1
    with sqlite3.connect(result.path) as database:
        assert defect_density(database, "module_0.py", as_of=as_of) == 0.0


def test_renamed_and_fixed_file_keeps_precise_hunk(tmp_path: Path, monkeypatch: Any) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    old = repo / "old_name.py"
    old.write_text("A = 1\nB = 2\nVALUE = 'wrong'\nC = 3\nD = 4\n")
    introduction = commit(repo, "add module")
    git(repo, "mv", "old_name.py", "new_name.py")
    new = repo / "new_name.py"
    new.write_text("A = 1\nB = 2\nVALUE = 'right'\nC = 3\nD = 4\n")
    commit(repo, "fix value and rename module")

    result = RepositoryIndexer(repo, max_workers=1).build()
    with sqlite3.connect(result.path) as database:
        row = database.execute(
            "SELECT intro_sha, path, intro_path, lines FROM bug_intro"
        ).fetchone()
    assert row == (introduction, "new_name.py", "old_name.py", json.dumps([3]))


def test_engine_version_change_forces_rebuild(tmp_path: Path, monkeypatch: Any) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    (repo / "main.py").write_text("VALUE = 1\n")
    commit(repo, "initial")
    first = RepositoryIndexer(repo).build()
    with sqlite3.connect(first.path) as database:
        assert database.execute(
            "SELECT value FROM meta WHERE key = 'engine_version'"
        ).fetchone() == (str(ENGINE_VERSION),)
        database.execute(
            "UPDATE meta SET value = ? WHERE key = 'engine_version'", (str(ENGINE_VERSION - 1),)
        )
        database.commit()
    second = RepositoryIndexer(repo).build()
    assert first.rebuilt
    assert second.rebuilt
    assert second.indexed_commits == 1


def test_sliding_window_matches_fresh_cold_index(tmp_path: Path, monkeypatch: Any) -> None:
    repo = repository(tmp_path)
    source = repo / "main.py"
    source.write_text("VALUE = 'wrong'\n")
    intro = commit(repo, "introduce wrong value")
    source.write_text("VALUE = 'right'\n")
    fix = commit(repo, "fix wrong value bug")
    (repo / "alpha.py").write_text("VALUE = 1\n")
    (repo / "beta.py").write_text("VALUE = 1\n")
    commit(repo, "add paired modules")
    (repo / "alpha.py").write_text("VALUE = 2\n")
    (repo / "beta.py").write_text("VALUE = 2\n")
    commit(repo, "update paired modules")
    (repo / "alpha.py").write_text("VALUE = 3\n")
    commit(repo, "update alpha")

    def snapshot(
        cache_name: str,
    ) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]], list[tuple[Any, ...]]]:
        monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / cache_name))
        result = RepositoryIndexer(repo, max_commits=5, max_workers=1).build()
        as_of = int(git(repo, "show", "-s", "--format=%ct", "HEAD"))
        with sqlite3.connect(result.path) as database:
            bug_rows = database.execute(
                "SELECT intro_sha, fix_sha, path, intro_path, lines, intro_ts, fix_ts "
                "FROM bug_intro ORDER BY intro_sha, fix_sha, path, lines"
            ).fetchall()
            cochange_rows = database.execute(
                "SELECT path, partner, support, confidence, last_sha "
                "FROM cochange ORDER BY path, partner"
            ).fetchall()
            risk_cochange_rows = [
                (item.partner, item.support, item.confidence, item.last_sha)
                for item in cochange_partners(database, "alpha.py", as_of=as_of)
            ]
        return bug_rows, cochange_rows, risk_cochange_rows

    incremental_cache = "incremental-cache"
    initial = snapshot(incremental_cache)
    assert len(initial[0]) == 1

    (repo / "beta.py").write_text("VALUE = 3\n")
    commit(repo, "update beta")
    incremental_after_intro_expires = snapshot(incremental_cache)
    cold_after_intro_expires = snapshot("cold-cache-intro-expired")
    assert incremental_after_intro_expires == cold_after_intro_expires
    assert [row[:2] for row in incremental_after_intro_expires[0]] == [(intro, fix)]

    (repo / "alpha.py").write_text("VALUE = 4\n")
    commit(repo, "update alpha again")
    incremental_after_fix_expires = snapshot(incremental_cache)
    cold_after_fix_expires = snapshot("cold-cache-fix-expired")
    assert incremental_after_fix_expires == cold_after_fix_expires
    assert incremental_after_fix_expires[0] == []


def test_single_commit_incremental_git_calls_do_not_scale_with_existing_merges(
    tmp_path: Path, monkeypatch: Any
) -> None:
    call_counts: list[int] = []
    for merge_count in (1, 6):
        case = tmp_path / f"case-{merge_count}"
        case.mkdir()
        repo = repository(case)
        main_branch = git(repo, "branch", "--show-current")
        (repo / "base.py").write_text("BASE = 1\n")
        commit(repo, "base")
        for number in range(merge_count):
            branch = f"feature-{number}"
            git(repo, "switch", "-c", branch)
            (repo / f"feature_{number}.py").write_text(f"VALUE = {number}\n")
            commit(repo, f"feature {number}")
            git(repo, "switch", main_branch)
            git(repo, "merge", "--no-ff", branch, "-m", f"merge feature {number}")

        cache = tmp_path / f"cache-{merge_count}"
        monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(cache))
        RepositoryIndexer(repo, since="10 years ago", max_workers=1).build()
        (repo / "latest.py").write_text("LATEST = 1\n")
        commit(repo, "one new mainline commit")

        indexer = RepositoryIndexer(repo, since="10 years ago", max_workers=1)
        original_run = indexer.git.run
        calls: list[tuple[str, ...]] = []

        def counted_run(
            cwd: Path,
            *args: str,
            input_text: str | None = None,
            _calls: list[tuple[str, ...]] = calls,
            _original: Any = original_run,
        ) -> str:
            _calls.append(args)
            return _original(cwd, *args, input_text=input_text)

        monkeypatch.setattr(indexer.git, "run", counted_run)
        result = indexer.build()
        assert result.indexed_commits == 1
        assert not result.rebuilt
        assert not [
            args
            for args in calls
            if len(args) > 1 and args[0] == "rev-list" and args[1].startswith("^")
        ]
        call_counts.append(len(calls))

    assert call_counts[0] == call_counts[1]
    assert call_counts[0] <= 7


def test_target_ref_does_not_rebuild_when_switching_feature_branches(
    tmp_path: Path, monkeypatch: Any
) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    (repo / "base.py").write_text("BASE = 1\n")
    commit(repo, "base")
    base_branch = git(repo, "branch", "--show-current")

    git(repo, "switch", "-c", "feature-one")
    (repo / "one.py").write_text("ONE = 1\n")
    commit(repo, "feature one")
    first = RepositoryIndexer(repo, ref=base_branch, max_workers=1).build()

    git(repo, "switch", base_branch)
    git(repo, "switch", "-c", "feature-two")
    (repo / "two.py").write_text("TWO = 2\n")
    commit(repo, "feature two")
    second = RepositoryIndexer(repo, ref=base_branch, max_workers=1).build()

    assert first.total_commits == second.total_commits == 1
    assert second.indexed_commits == 0
    assert not second.rebuilt


def test_promisor_remote_failure_suggests_full_clone(tmp_path: Path, monkeypatch: Any) -> None:
    class FailedCommand:
        returncode = 128
        stdout = ""
        stderr = "fatal: could not fetch object from promisor remote"

    def failed_run(*_args: object, **_kwargs: object) -> FailedCommand:
        return FailedCommand()

    monkeypatch.setattr(subprocess, "run", failed_run)
    with pytest.raises(GitError, match=r"full clone.*git fetch --refetch"):
        GitReader.run(tmp_path, "show", "HEAD:file.py")
