"""Behavioral coverage for review policy, history, baselines, reports and onboarding."""

import json
import sqlite3
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from devscope.analyzer import CodebaseAnalyzer
from devscope.cli import cli
from devscope.config import load_config, read_config
from devscope.coverage import read_coverage
from devscope.index.git_reader import GitReader
from devscope.index.incremental import RepositoryIndexer
from devscope.onboarding import onboarding_map
from devscope.reports import report_html, report_markdown, source_link
from devscope.review import create_baseline, history, review_repository, source_files
from devscope.risk.features import author_prior_commits
from tests.test_comparison import commit, git


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.com")
    (tmp_path / "app.py").write_text("pass\n" * 3)
    commit(tmp_path, "base")
    return tmp_path


def test_target_policy_and_baseline_cannot_be_weakened_by_pr(repository: Path) -> None:
    root = repository
    (root / ".devscope.json").write_text(json.dumps({"large_file_lines": 3}))
    (root / "old.py").write_text("pass\n" * 4)
    commit(root, "policy and existing debt")
    git(root, "checkout", "-b", "feature")
    (root / "old.py").write_text("pass\n" * 6)
    (root / "new.py").write_text("pass\n" * 4)
    # A PR cannot accept its own warnings or break parsing of the target policy.
    (root / ".devscope.json").write_text("not JSON")
    (root / ".devscope-baseline.json").write_text("not JSON")
    commit(root, "feature")
    report = review_repository(root, "main")
    assert report["new_warnings"] == 1
    assert {(item["path"], item["status"]) for item in report["findings"]} == {
        ("old.py", "existing"),
        ("new.py", "new"),
    }
    output = CliRunner().invoke(
        cli, ["review", str(root), "--base", "main", "--fail-on-new", "--format", "json"]
    )
    assert output.exit_code == 2, output.output
    assert json.loads(output.output)["new_warnings"] == 1


def test_existing_findings_do_not_fail_gate_and_baselines_are_stable(repository: Path) -> None:
    root = repository
    (root / ".devscope.json").write_text(json.dumps({"large_file_lines": 2}))
    first = create_baseline(root)
    (root / "app.py").write_text("pass\n" * 5)
    assert create_baseline(root)["accepted"] == first["accepted"]
    (root / ".devscope-baseline.json").write_text(json.dumps(first))
    commit(root, "accepted legacy finding")
    report = review_repository(root, "HEAD")
    assert report["new_warnings"] == 0
    assert report["findings"][0]["status"] == "accepted"
    output = CliRunner().invoke(
        cli, ["review", str(root), "--base", "HEAD", "--fail-on-new", "--format", "json"]
    )
    assert output.exit_code == 0, output.output


def test_review_features_exclude_the_prs_own_commits(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = repository
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(root.parent / "review-cache"))
    base = git(root, "rev-parse", "HEAD")
    git(root, "config", "user.name", "Feature Author")
    git(root, "config", "user.email", "feature@example.com")
    (root / "app.py").write_text("pass\n" * 4)
    commit(root, "first PR commit")
    (root / "app.py").write_text("pass\n" * 5)
    commit(root, "second PR commit")

    report = review_repository(root, base)
    index = RepositoryIndexer(root, ref=base)
    as_of = GitReader(root).commit_info(base).committed_at + 1
    with sqlite3.connect(index.path) as database:
        assert author_prior_commits(
            database, "app.py", "feature@example.com", as_of=as_of
        ) == 0
    assert report["risk_files"][0]["path"] == "app.py"


def test_history_and_cochanges_preserve_unusual_paths(repository: Path) -> None:
    root = repository
    name = "space \nünicode.py"
    (root / name).write_text("pass\n")
    commit(root, "pair one")
    (root / name).write_text("pass\npass\n")
    (root / "app.py").write_text("pass\n" * 4)
    commit(root, "pair two")
    (root / name).write_text("pass\n" * 3)
    (root / "app.py").write_text("pass\n" * 5)
    commit(root, "pair three")
    counts, pairs, total = history(root, "HEAD", 2)
    assert total == 2
    assert counts[name] == 2
    assert pairs[tuple(sorted((name, "app.py")))] == 2


def test_package_excludes_and_hidden_checkout(repository: Path) -> None:
    root = repository
    for package in ("packages/api", "packages/web"):
        (root / package).mkdir(parents=True)
        (root / package / "main.py").write_text("pass\n" * 4)
    (root / "packages/api/generated").mkdir()
    (root / "packages/api/generated/code.py").write_text("pass\n" * 100)
    (root / ".devscope.json").write_text(
        json.dumps(
            {
                "packages": ["packages/api", "packages/web"],
                "exclude": ["**/generated/**"],
                "large_file_lines": 3,
            }
        )
    )
    commit(root, "packages")
    report = review_repository(root, "HEAD", packages=("packages/api",))
    assert [item["path"] for item in report["findings"]] == ["packages/api/main.py"]
    with pytest.raises(ValueError, match="outside configured"):
        review_repository(root, "HEAD", packages=("other",))
    hidden = root / ".checkout"
    hidden.mkdir()
    (hidden / "main.py").write_text("pass\n")
    assert CodebaseAnalyzer(hidden).analyze().total_files == 1


@pytest.mark.parametrize(
    "settings",
    [
        {"unknown": 1},
        {"history_limit": True},
        {"history_limit": 0},
        {"packages": ["../escape"]},
        {"packages": ["/abs"]},
        {"exclude": "generated"},
    ],
)
def test_invalid_settings_fail(settings: dict) -> None:
    with pytest.raises(ValueError):
        read_config(settings)


def test_patch_coverage_and_unknown_lines(repository: Path) -> None:
    root = repository
    base = git(root, "rev-parse", "HEAD")
    (root / "app.py").write_text("pass\n" * 6)
    head = commit(root, "three new lines")
    report_path = root / "coverage.info"
    report_path.write_text("SF:app.py\nDA:4,0\nDA:5,1\nend_of_record\n")
    report = review_repository(root, base, coverage_path=report_path, coverage_commit=head)
    assert report["coverage"] == {
        "available": True,
        "commit": head,
        "covered": 1,
        "uncovered": 1,
        "unmapped_added_lines": 1,
        "percent": 50.0,
    }
    assert report["findings"][0]["evidence"]["uncovered_lines"] == [4]
    assert report["checklist"][0]["line"] == 4
    with pytest.raises(ValueError, match="coverage-commit"):
        review_repository(root, base, coverage_path=report_path)
    with pytest.raises(ValueError, match="coverage-commit"):
        review_repository(root, base, coverage_path=report_path, coverage_commit=base)
    report_path.write_text("SF:other.py\nDA:1,1\nend_of_record\n")
    unknown = review_repository(root, base, coverage_path=report_path, coverage_commit=head)
    assert unknown["coverage"]["percent"] is None
    assert unknown["warnings"]
    assert unknown["new_warnings"] == 0


def test_coverage_formats_duplicate_entries_and_safe_paths(tmp_path: Path) -> None:
    report = tmp_path / "coverage.info"
    report.write_text(
        "SF:C:\\build\\repo\\src\\main.py\nDA:3,0\nend_of_record\nSF:C:\\build\\repo\\src\\main.py\nDA:3,2\nend_of_record\nSF:../escape.py\nDA:1,0\n"
    )
    assert read_coverage(report, "C:/build/repo") == {"src/main.py": {3: True}}
    report.write_text(
        '<coverage><packages><package><classes><class filename="src/main.py"><lines><line number="3" hits="0"/></lines></class></classes></package></packages></coverage>'
    )
    assert read_coverage(report, str(tmp_path)) == {"src/main.py": {3: False}}
    report.write_text('<!DOCTYPE coverage [<!ENTITY x "bad">]><coverage/>')
    with pytest.raises(ValueError, match="DTD"):
        read_coverage(report, str(tmp_path))
    report.write_text("SF:app.py\nDA:1,-1\n")
    with pytest.raises(ValueError, match="nonnegative"):
        read_coverage(report, str(tmp_path))


def test_onboarding_does_not_execute_declared_commands(tmp_path: Path) -> None:
    (tmp_path / "main.py").write_text("pass\n")
    (tmp_path / "test_app.py").write_text("assert True\n")
    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {"build": "touch SHOULD_NOT_EXIST"}})
    )
    (tmp_path / "pyproject.toml").write_text('[project.scripts]\nhello = "example:main"\n')
    report = onboarding_map(tmp_path)
    assert not (tmp_path / "SHOULD_NOT_EXIST").exists()
    assert report["entry_points"][0]["path"] == "main.py"
    assert report["tests"] == ["test_app.py"]
    assert len(report["commands"]) == 2
    assert "touch SHOULD_NOT_EXIST" in report_markdown(report)
    assert report_html(report).startswith("<!doctype html>")


def test_reports_escape_repository_text_and_link_to_exact_commit(repository: Path) -> None:
    root = repository
    base = git(root, "rev-parse", "HEAD")
    filename = "<img src=x onerror=alert(1)>.py"
    (root / filename).write_text("pass\n")
    head = commit(root, "untrusted filename")
    report = review_repository(root, base)
    markdown = report_markdown(report, "https://github.com/owner/repo")
    html = report_html(report, "https://github.com/owner/repo")
    assert "<img src=x" not in html
    assert "&lt;img src=x" in html
    assert f"/blob/{head}/%3Cimg" in markdown
    assert "Filter files and evidence" in html
    for url in (
        "javascript:alert(1)",
        "https://user@github.com/owner/repo",
        "https://other.com/owner/repo",
    ):
        with pytest.raises(ValueError):
            source_link(url, head, filename)


def test_review_preserves_dirty_tree_and_onboard_html_output(repository: Path) -> None:
    root = repository
    (root / "dirty.py").write_text("pass\n" * 1000)
    before = git(root, "status", "--porcelain")
    report = review_repository(root, "HEAD")
    assert not report["findings"]
    assert git(root, "status", "--porcelain") == before
    output = root / "report.html"
    result = CliRunner().invoke(
        cli, ["onboard", str(root), "--format", "html", "--output", str(output)]
    )
    assert result.exit_code == 0, result.output
    assert "Repository onboarding" in output.read_text()


def test_shallow_clone_fails_clearly(repository: Path, tmp_path_factory) -> None:
    destination = tmp_path_factory.mktemp("clones") / "shallow"
    subprocess.run(
        ["git", "clone", "--depth", "1", repository.as_uri(), str(destination)],
        check=True,
        capture_output=True,
    )
    with pytest.raises(ValueError, match="full Git history"):
        review_repository(destination, "HEAD")


def test_baseline_command_and_configured_scan(repository: Path) -> None:
    root = repository
    (root / ".devscope.json").write_text(
        json.dumps({"large_file_lines": 2, "exclude": ["ignored.py"]})
    )
    (root / "ignored.py").write_text("pass\n" * 900)
    assert "ignored.py" not in source_files(root, load_config(root))
    output = root / ".devscope-baseline.json"
    result = CliRunner().invoke(cli, ["baseline", str(root), "--output", str(output)])
    assert result.exit_code == 0, result.output
    assert len(json.loads(output.read_text())["accepted"]) == 1


def test_cobertura_sources_resolve_to_repository_paths(tmp_path: Path) -> None:
    report = tmp_path / "coverage.xml"
    report.write_text(
        '<coverage><sources><source>/build/repo/src</source></sources><packages><package><classes><class filename="app.py"><lines><line number="1" hits="2"/></lines></class></classes></package></packages></coverage>'
    )
    assert read_coverage(report, "/build/repo") == {"src/app.py": {1: True}}
    with pytest.raises(ValueError, match="No usable"):
        read_coverage(report, "/different/repo")


def test_package_paths_normalize_and_legacy_hotspots_are_removed(repository: Path) -> None:
    assert read_config({"packages": ["./packages/api/"]}).packages == ["packages/api"]
    report = review_repository(repository, "HEAD")
    assert report["schema_version"] == 2
    assert "history_hotspots" not in report
    assert "History-aware hotspots" not in report_markdown(report)
    assert "History-aware hotspots" not in report_html(report)
    assert "uncalibrated weights" not in report_markdown(report)
    assert "uncalibrated weights" not in report_html(report)


def test_scans_detect_modern_python_dependencies_and_package_manifests(tmp_path: Path) -> None:
    (tmp_path / "api").mkdir()
    (tmp_path / "api/pyproject.toml").write_text(
        '[project]\ndependencies = ["requests>=2", "rich[extra]>=13"]\n'
    )
    (tmp_path / ".devscope.json").write_text('{"packages": ["api"]}')
    (tmp_path / "api/app.py").write_text("pass\n")
    result = CodebaseAnalyzer(tmp_path).analyze()
    assert result.dependencies[0].manifest_file == "api/pyproject.toml"
    assert result.dependencies[0].dependencies == ["requests", "rich"]


def test_markdown_filename_cannot_break_source_link(repository: Path) -> None:
    root = repository
    base = git(root, "rev-parse", "HEAD")
    (root / "name](https:evil).py").write_text("pass\n")
    commit(root, "markdown punctuation")
    markdown = report_markdown(review_repository(root, base), "https://github.com/owner/repo")
    from markdown_it import MarkdownIt

    links = []
    for token in MarkdownIt().parse(markdown):
        for child in token.children or []:
            if child.type == "link_open":
                links.append(child.attrGet("href"))
    assert links == [
        source_link(
            "https://github.com/owner/repo", git(root, "rev-parse", "HEAD"), "name](https:evil).py"
        )
    ]


def test_pr_ignore_attributes_cannot_hide_new_warnings(repository: Path) -> None:
    root = repository
    base = git(root, "rev-parse", "HEAD")
    (root / "hidden_from_archive.py").write_text("pass\n" * 501)
    (root / "ignored_but_tracked.py").write_text("pass\n" * 501)
    (root / ".gitattributes").write_text("hidden_from_archive.py export-ignore\n")
    (root / ".gitignore").write_text("ignored_but_tracked.py\n")
    git(root, "add", "-f", "ignored_but_tracked.py")
    commit(root, "attempt to hide committed findings")
    report = review_repository(root, base)
    assert report["new_warnings"] == 2
    assert {item["path"] for item in report["findings"]} == {
        "hidden_from_archive.py",
        "ignored_but_tracked.py",
    }
