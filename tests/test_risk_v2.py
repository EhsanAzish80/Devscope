"""Risk v2 evidence, provenance, graph and performance acceptance tests."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional

import pytest

from devscope.graph.imports import import_edges
from devscope.index.incremental import RepositoryIndexer
from devscope.index.store import IndexStore
from devscope.reports import report_html, report_markdown
from devscope.review import review_repository
from devscope.risk.evidence import build_evidence, owners
from devscope.risk.features import PRFeatures, importer_paths, pr_features
from devscope.risk.model import RiskModel, RiskScore, score


def git(
    repo: Path,
    *args: str,
    env: Optional[dict[str, str]] = None,  # noqa: UP045 - CI retains Python 3.9.
) -> str:
    completed = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    return completed.stdout.strip()


def commit_at(repo: Path, message: str, timestamp: int) -> str:
    git(repo, "add", ".")
    environment = os.environ.copy()
    date = f"@{timestamp} +0000"
    environment.update({"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date})
    git(repo, "commit", "-m", message, env=environment)
    return git(repo, "rev-parse", "HEAD")


def scripted_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Alice Example")
    git(repo, "config", "user.email", "alice@example.com")
    base = 1_780_300_000
    (repo / "billing").mkdir()
    (repo / "billing/service.py").write_text("def charge():\n    return 'wrong'\n")
    (repo / "billing/models.py").write_text("PRICE = 1\n")
    commit_at(repo, "introduce charge", base)
    (repo / "billing/service.py").write_text("def charge():\n    return 'right'\n")
    commit_at(repo, "fix charge bug", base + 100)
    for offset in (200, 300, 400):
        (repo / "billing/service.py").write_text(
            f"def charge():\n    return 'right'\n\nCOUNT = {offset}\n"
        )
        (repo / "billing/models.py").write_text(f"PRICE = {offset}\n")
        commit_at(repo, f"paired update {offset}", base + offset)
    git(repo, "switch", "-q", "-c", "feature")
    (repo / "billing/service.py").write_text(
        "def charge():\n    return 'right'\n\nCOUNT = 500\nEXTRA = True\n"
        + "".join(f"VALUE_{number} = {number}\n" for number in range(100))
    )
    commit_at(
        repo,
        "expand billing\n\nCo-Authored-By: Claude <claude@example.com>",
        base + 500,
    )
    return repo


def test_golden_evidence_json_on_scripted_repo(tmp_path: Path, monkeypatch: Any) -> None:
    repo = scripted_repo(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr("devscope.review.graph_available", lambda: False)
    report = review_repository(repo, "main")
    actual = report["risk_files"]
    expected = json.loads(
        (Path(__file__).parent / "golden/risk_evidence_v2.json").read_text(encoding="utf-8")
    )
    assert actual == expected
    defect = next(item for item in actual[0]["evidence"] if item["kind"] == "defect_history")
    assert len(defect["refs"][0]) == 7
    assert actual[0]["context"]["ai_authored_lines"] == 102
    assert all(item["weight"] > 0 for item in actual[0]["evidence"])
    assert all(item["weight"] < 0 for item in actual[0]["mitigating"])
    markdown = report_markdown(report)
    html = report_html(report)
    assert "Mitigating factors" not in markdown
    assert "PR changes +102/−1 lines" in markdown
    assert "<summary>Mitigating factors</summary>" in html
    assert "recent changes weighted higher" in html


def test_500_file_features_are_under_two_seconds(tmp_path: Path) -> None:
    with IndexStore(tmp_path / "index.sqlite") as store:
        model = RiskModel()
        started = time.perf_counter()
        for number in range(500):
            features = pr_features(
                store.connection,
                f"src/file_{number}.py",
                "author@example.com",
                {f"src/file_{number}.py"},
                10,
                2,
                as_of=1_800_000_000,
                graph_enabled=False,
            )
            model.score(features)
        elapsed = time.perf_counter() - started
    assert elapsed < 2.0, elapsed


def test_importers_are_point_in_time_and_depth_two(tmp_path: Path) -> None:
    with IndexStore(tmp_path / "index.sqlite") as store:
        database = store.connection
        for sha, path, landed in (("a", "core.py", 10), ("b", "api.py", 20), ("c", "web.py", 30)):
            database.execute(
                "INSERT INTO commits VALUES (?, 0, ?, ?, 'A', 'a@x', '', 0, 0, 1, 1, 0, '[]')",
                (sha, landed, landed),
            )
            database.execute(
                "INSERT INTO file_changes VALUES (?, ?, NULL, 1, 0, 1, 0)", (sha, path)
            )
        database.execute("INSERT INTO imports VALUES ('api.py', 'core.py', 'b', 20)")
        database.execute("INSERT INTO imports VALUES ('web.py', 'api.py', 'c', 30)")
        assert importer_paths(database, "core.py", as_of=30) == ["api.py"]
        assert importer_paths(database, "core.py", as_of=31) == ["api.py", "web.py"]


def test_owners_use_names_except_for_github_noreply_logins(tmp_path: Path) -> None:
    with IndexStore(tmp_path / "index.sqlite") as store:
        database = store.connection
        identities = (
            ("a", "Alice Smith", "alice@example.com"),
            ("b", "Ignored", "123+octocat@users.noreply.github.com"),
            ("c", "Ignored Too", "hubot@users.noreply.github.com"),
        )
        for number, (sha, name, email) in enumerate(identities, 1):
            database.execute(
                "INSERT INTO commits VALUES (?, 0, ?, ?, ?, ?, '', 0, 0, 1, 1, 0, '[]')",
                (sha, number, number, name, email),
            )
            database.execute(
                "INSERT INTO file_changes VALUES (?, 'app.py', NULL, 1, 0, 1, 0)", (sha,)
            )
        assert owners(database, "app.py", as_of=10) == [
            "Alice Smith",
            "@octocat",
            "@hubot",
        ]


def test_defect_text_count_is_not_capped_with_refs(tmp_path: Path) -> None:
    with IndexStore(tmp_path / "index.sqlite") as store:
        database = store.connection
        for number in range(12):
            sha = f"{number:040x}"
            database.execute(
                "INSERT INTO commits VALUES (?, 0, ?, ?, 'A', 'a@x', '', 1, 0, 1, 1, 1, '[]')",
                (sha, number + 1, number + 1),
            )
            database.execute(
                "INSERT INTO bug_intro VALUES (?, ?, 'app.py', 'app.py', '[1]', 0, ?)",
                (f"intro-{number}", sha, number + 1),
            )
        features = PRFeatures(1.0, 0, 0.0, 0, 0, 0.0, 0.0, None, None)
        scored = RiskScore(0.8, 1.0, "global", {"defect_density": 1.0})
        evidence = build_evidence(
            database, "app.py", features, scored, {"app.py"}, as_of=100, rank=1
        )["evidence"][0]
        assert evidence["text"] == "12 bug fixes traced to this file in 12 months"
        assert len(evidence["refs"]) == 10


def test_zero_valued_non_events_are_not_evidence(tmp_path: Path) -> None:
    with IndexStore(tmp_path / "index.sqlite") as store:
        features = PRFeatures(0.0, 0, 0.0, 0, 0, 0.0, 0.0, 0, 0)
        scored = RiskScore(
            0.8,
            1.0,
            "global",
            {
                "defect_density": 1.0,
                "recent_fix_count": 1.0,
                "missing_cochange": -1.0,
                "author_prior_commits": 0.5,
            },
        )
        result = build_evidence(
            store.connection, "app.py", features, scored, {"app.py"}, as_of=100, rank=1
        )
        assert result["evidence"] == [
            {
                "kind": "first_touch",
                "weight": 0.5,
                "text": "Author's first change to this file",
            }
        ]
        assert result["mitigating"] == []


def test_global_score_is_monotonic_in_raw_score(tmp_path: Path) -> None:
    with IndexStore(tmp_path / "index.sqlite") as store:
        assert RiskModel().fitted
        features = pr_features(
            store.connection,
            "app.py",
            "author@example.com",
            {"app.py"},
            5,
            1,
            as_of=100,
            graph_enabled=False,
        )
        lower = score(features)
        higher = score(replace(features, lines_changed=features.lines_changed + 2.0))
        assert lower.calibration == higher.calibration == "global"
        assert lower.raw < higher.raw
        assert lower.risk < higher.risk


def test_import_graph_incremental_matches_cold_and_respects_as_of(
    tmp_path: Path, monkeypatch: Any
) -> None:
    pytest.importorskip("tree_sitter_language_pack")
    repo = tmp_path / "graph-repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Graph Test")
    git(repo, "config", "user.email", "graph@example.com")
    (repo / "lib.py").write_text("VALUE = 1\n")
    (repo / "app.py").write_text("from lib import VALUE\n")
    commit_at(repo, "initial import", 1_780_400_000)

    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "incremental-cache"))
    first = RepositoryIndexer(repo, since="10 years ago", max_workers=1).build()
    with sqlite3.connect(first.path) as database:
        assert importer_paths(database, "lib.py", as_of=1_780_400_001) == ["app.py"]

    (repo / "app.py").write_text("VALUE = 2\n")
    commit_at(repo, "remove import", 1_780_400_100)
    incremental = RepositoryIndexer(repo, since="10 years ago", max_workers=1).build()
    with sqlite3.connect(incremental.path) as database:
        incremental_rows = database.execute(
            "SELECT path, imported_path, source_commit, landed_at FROM imports ORDER BY 1, 2, 3"
        ).fetchall()
        assert importer_paths(database, "lib.py", as_of=1_780_400_001) == ["app.py"]
        assert importer_paths(database, "lib.py", as_of=1_780_400_101) == []

    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cold-cache"))
    cold = RepositoryIndexer(repo, since="10 years ago", max_workers=1).build()
    with sqlite3.connect(cold.path) as database:
        cold_rows = database.execute(
            "SELECT path, imported_path, source_commit, landed_at FROM imports ORDER BY 1, 2, 3"
        ).fetchall()
    assert incremental_rows == cold_rows


@pytest.mark.parametrize(
    ("path", "source", "target"),
    [
        ("app.py", "from lib import value\n", "lib.py"),
        ("app.ts", "import {x} from './lib'\n", "lib.ts"),
        ("app.go", 'import "example/project/lib"\n', "lib.go"),
        ("app.swift", "import Lib\n", "Lib.swift"),
        ("app.rs", "use crate::lib::value;\n", "lib.rs"),
    ],
)
def test_tree_sitter_extracts_supported_imports(path: str, source: str, target: str) -> None:
    pytest.importorskip("tree_sitter_language_pack")
    assert target in import_edges(path, source, {path, target})
