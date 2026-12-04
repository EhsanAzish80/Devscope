"""Integration tests for committed PR comparisons."""

import json
import subprocess
from pathlib import Path

from click.testing import CliRunner

from devscope.cli import cli
from devscope.comparison import compare_revisions


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def commit(root: Path, message: str) -> str:
    git(root, "add", ".")
    git(root, "-c", "commit.gpgsign=false", "commit", "-m", message)
    return git(root, "rev-parse", "HEAD")


def test_merge_base_and_dirty_tree(tmp_path: Path) -> None:
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.com")
    (tmp_path / "app.py").write_text("print('base')\n")
    base = commit(tmp_path, "base")
    git(tmp_path, "checkout", "-b", "feature")
    (tmp_path / "test_app.py").write_text("assert True\n")
    head = commit(tmp_path, "test")
    git(tmp_path, "checkout", "main")
    (tmp_path / "unrelated.py").write_text("print('target only')\n")
    target = commit(tmp_path, "target advanced")
    git(tmp_path, "checkout", "feature")
    (tmp_path / "dirty.py").write_text("print('untracked')\n")
    before = git(tmp_path, "status", "--porcelain")
    result = compare_revisions(tmp_path, "main")
    assert result["base_commit"] == base
    assert result["head_commit"] == head
    assert result["target_commit"] == target
    assert result["metrics"]["files"] == {"base": 1, "head": 2, "delta": 1}
    assert result["metrics"]["test_files"]["delta"] == 1
    assert git(tmp_path, "status", "--porcelain") == before
    output = CliRunner().invoke(
        cli, ["compare", str(tmp_path), "--base", "main", "--format", "json"]
    )
    assert output.exit_code == 0, output.output
    assert json.loads(output.output) == result
    identical = compare_revisions(tmp_path, "HEAD")
    assert all(metric["delta"] == 0 for metric in identical["metrics"].values())
    assert identical["review_areas"] == []


def test_invalid_ref_is_actionable(tmp_path: Path) -> None:
    result = CliRunner().invoke(cli, ["compare", str(tmp_path), "--base", "missing"])
    assert result.exit_code != 0
    assert "fetch full Git history" in result.output


def test_symlinks_are_not_followed(tmp_path: Path) -> None:
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.com")
    (tmp_path / "app.py").write_text("print('base')\n")
    commit(tmp_path, "base")
    (tmp_path / "external.py").symlink_to("/etc/passwd")
    commit(tmp_path, "symlink")
    result = compare_revisions(tmp_path, "HEAD~1")
    assert result["metrics"]["files"]["delta"] == 0


def test_review_area_transitions() -> None:
    from devscope.comparison import compare_results, comparison_markdown
    from devscope.models import AnalysisResult, RiskHotspot

    def area(path: str, lines: int) -> RiskHotspot:
        return RiskHotspot(
            file_path=path,
            risk_score=60,
            lines_of_code=lines,
            reason="Large file",
            depth=1,
            has_nearby_tests=False,
        )

    base = AnalysisResult(
        "repo", 2, 2000, {}, [], 0, hotspots=[area("old.py", 1000), area("keep.py", 1000)]
    )
    head = AnalysisResult(
        "repo", 2, 2500, {}, [], 0, hotspots=[area("new.py", 1000), area("keep.py", 1500)]
    )
    result = compare_results(base, head)
    assert [(item["file_path"], item["status"]) for item in result["review_areas"]] == [
        ("keep.py", "changed"),
        ("new.py", "added"),
        ("old.py", "removed"),
    ]
    markdown = comparison_markdown({"base_commit": "abc", "head_commit": "def", **result})
    assert "Base: 1000 lines" in markdown
    assert "Head: 1500 lines" in markdown
    assert "| Lines | 2000 | 2500 | +500 |" in markdown


def test_comparison_keeps_review_areas_beyond_top_ten(tmp_path: Path) -> None:
    from devscope.comparison import _snapshot

    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.com")
    for index in range(12):
        (tmp_path / f"module_{index}.py").write_text("pass\n" * (510 + index))
    base = commit(tmp_path, "twelve review areas")
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    result = _snapshot(tmp_path, base, snapshot)
    import shutil

    shutil.rmtree(snapshot)
    assert len(result.hotspots) == 12
    (tmp_path / "module_11.py").write_text("pass\n" * 600)
    commit(tmp_path, "one changed review area")
    comparison = compare_revisions(tmp_path, base)
    assert [(area["file_path"], area["status"]) for area in comparison["review_areas"]] == [
        ("module_11.py", "changed")
    ]
