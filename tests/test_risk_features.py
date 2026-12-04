"""Point-in-time feature tests for leakage-free historical replay."""

from __future__ import annotations

import inspect
import os
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

from devscope.index.git_reader import GitReader
from devscope.index.incremental import RepositoryIndexer
from devscope.risk.features import (
    author_prior_commits,
    blast_radius,
    churn_90d,
    cochange_partners,
    defect_density,
    distinct_authors_12m,
    history_features,
    importer_paths,
    log_lines_changed,
    missing_cochange_score,
    pr_features,
    recent_fix_count,
    uncovered_added_lines,
)


def git(repo: Path, *args: str) -> str:
    completed = subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True, check=True)
    return completed.stdout.strip()


def commit_at(repo: Path, message: str, timestamp: int) -> str:
    git(repo, "add", ".")
    environment = os.environ.copy()
    date = f"@{timestamp} +0000"
    environment.update({"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date})
    subprocess.run(
        ["git", "commit", "-m", message],
        cwd=repo,
        env=environment,
        text=True,
        capture_output=True,
        check=True,
    )
    return git(repo, "rev-parse", "HEAD")


def merge_at(repo: Path, branch: str, message: str, timestamp: int) -> str:
    environment = os.environ.copy()
    date = f"@{timestamp} +0000"
    environment.update({"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date})
    subprocess.run(
        ["git", "merge", "--no-ff", branch, "-m", message],
        cwd=repo,
        env=environment,
        text=True,
        capture_output=True,
        check=True,
    )
    return git(repo, "rev-parse", "HEAD")


def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Devscope Test")
    git(repo, "config", "user.email", "devscope@example.com")
    return repo


def test_every_public_feature_requires_explicit_as_of() -> None:
    functions = [
        defect_density,
        recent_fix_count,
        churn_90d,
        distinct_authors_12m,
        author_prior_commits,
        cochange_partners,
        missing_cochange_score,
        log_lines_changed,
        blast_radius,
        uncovered_added_lines,
        history_features,
        importer_paths,
        pr_features,
    ]
    for function in functions:
        parameter = inspect.signature(function).parameters["as_of"]
        assert parameter.default is inspect.Parameter.empty
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY


def test_features_at_as_of_match_index_truncated_at_same_time(
    tmp_path: Path, monkeypatch: Any
) -> None:
    repo = repository(tmp_path)
    base = 1_780_000_000
    source = repo / "main.py"
    peer = repo / "peer.py"
    source.write_text("VALUE = 'wrong'\n")
    peer.write_text("PEER = 1\n")
    commit_at(repo, "introduce wrong value", base)
    source.write_text("VALUE = 'right'\n")
    commit_at(repo, "fix wrong value bug", base + 100)
    source.write_text("VALUE = 'right'\nCOUNT = 1\n")
    peer.write_text("PEER = 2\n")
    commit_at(repo, "update paired files", base + 200)
    as_of = base + 200

    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "truncated-cache"))
    truncated = RepositoryIndexer(repo, since="10 years ago", max_workers=1).build()

    source.write_text("VALUE = 'right'\nCOUNT = 2\n")
    peer.write_text("PEER = 3\n")
    commit_at(repo, "future paired update", base + 300)
    source.write_text("VALUE = 'future wrong'\nCOUNT = 2\n")
    commit_at(repo, "introduce future failure", base + 400)
    source.write_text("VALUE = 'right'\nCOUNT = 2\n")
    commit_at(repo, "fix future regression bug", base + 500)

    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "full-cache"))
    full = RepositoryIndexer(repo, since="10 years ago", max_workers=1).build()

    with sqlite3.connect(truncated.path) as truncated_db, sqlite3.connect(full.path) as full_db:
        truncated_features = history_features(
            truncated_db,
            "main.py",
            "devscope@example.com",
            {"main.py"},
            as_of=as_of,
        )
        full_features = history_features(
            full_db,
            "main.py",
            "devscope@example.com",
            {"main.py"},
            as_of=as_of,
        )
        assert full_features == truncated_features
        assert cochange_partners(full_db, "main.py", as_of=as_of) == cochange_partners(
            truncated_db, "main.py", as_of=as_of
        )
        assert recent_fix_count(full_db, "main.py", as_of=base + 500) == 1
        assert recent_fix_count(full_db, "main.py", as_of=base + 501) == 2
        assert recent_fix_count(full_db, "main.py", as_of=as_of) == 1


def test_branch_commits_are_hidden_until_after_first_parent_landing(
    tmp_path: Path, monkeypatch: Any
) -> None:
    repo = repository(tmp_path)
    base = 1_780_100_000
    (repo / "base.py").write_text("BASE = 1\n")
    commit_at(repo, "base", base)
    main_branch = git(repo, "branch", "--show-current")

    git(repo, "switch", "-c", "feature")
    (repo / "feature.py").write_text("FEATURE = 1\n")
    feature_sha = commit_at(repo, "feature work", base + 100)

    git(repo, "switch", main_branch)
    (repo / "mainline.py").write_text("MAINLINE = 1\n")
    mainline_sha = commit_at(repo, "mainline X", base + 200)
    merge_sha = merge_at(repo, "feature", "merge feature", base + 300)

    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    result = RepositoryIndexer(repo, since="10 years ago", max_workers=1).build()
    with sqlite3.connect(result.path) as database:
        landings = dict(
            database.execute(
                "SELECT sha, landed_at FROM commits WHERE sha IN (?, ?, ?)",
                (feature_sha, mainline_sha, merge_sha),
            ).fetchall()
        )
        assert landings[mainline_sha] == base + 200
        assert landings[merge_sha] == base + 300
        assert landings[feature_sha] == base + 300

        assert (
            author_prior_commits(database, "feature.py", "devscope@example.com", as_of=base + 200)
            == 0
        )
        assert (
            author_prior_commits(database, "feature.py", "devscope@example.com", as_of=base + 300)
            == 0
        )
        assert (
            author_prior_commits(database, "feature.py", "devscope@example.com", as_of=base + 301)
            == 1
        )
        assert (
            author_prior_commits(database, "mainline.py", "devscope@example.com", as_of=base + 200)
            == 0
        )
        assert (
            author_prior_commits(database, "mainline.py", "devscope@example.com", as_of=base + 300)
            == 1
        )


def test_git_reader_uses_mailmap_aware_author_identity(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    (repo / ".mailmap").write_text(
        "Canonical Author <canonical@example.com> Alias Author <alias@example.com>\n"
    )
    commit_at(repo, "add mailmap", 1_780_200_000)
    (repo / "main.py").write_text("VALUE = 1\n")
    git(repo, "add", ".")
    environment = os.environ.copy()
    environment.update(
        {
            "GIT_AUTHOR_NAME": "Alias Author",
            "GIT_AUTHOR_EMAIL": "alias@example.com",
            "GIT_AUTHOR_DATE": "@1780200100 +0000",
            "GIT_COMMITTER_DATE": "@1780200100 +0000",
        }
    )
    subprocess.run(
        ["git", "commit", "-m", "aliased author"],
        cwd=repo,
        env=environment,
        text=True,
        capture_output=True,
        check=True,
    )
    sha = git(repo, "rev-parse", "HEAD")
    reader = GitReader(repo)
    single = reader.commit_info(sha)
    batched = reader.commit_infos([sha])[sha]
    assert (single.author_name, single.author_email) == (
        "Canonical Author",
        "canonical@example.com",
    )
    assert (batched.author_name, batched.author_email) == (
        "Canonical Author",
        "canonical@example.com",
    )
