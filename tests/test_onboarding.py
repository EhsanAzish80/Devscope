"""Execute the comparison command shipped in the onboarding workflow."""

import os
import subprocess
import sys
from pathlib import Path

from tests.test_comparison import commit, git


def test_workflow_compares_explicit_pr_head(tmp_path: Path) -> None:
    workflow = (Path(__file__).parents[1] / "examples/pr-comparison.yml").read_text()
    command = next(
        line.strip().removeprefix("run: ")
        for line in workflow.splitlines()
        if line.strip().startswith("run: devscope compare")
    )
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.com")
    (tmp_path / "app.py").write_text("pass\n")
    base = commit(tmp_path, "base")
    git(tmp_path, "checkout", "-b", "feature")
    (tmp_path / "test_app.py").write_text("assert True\n")
    head = commit(tmp_path, "head")
    # Ensure the example uses the event's head SHA even when HEAD is elsewhere.
    git(tmp_path, "checkout", "main")
    summary = tmp_path / "summary.md"
    subprocess.run(
        command,
        shell=True,
        check=True,
        cwd=tmp_path,
        env={
            **os.environ,
            "BASE_SHA": base,
            "HEAD_SHA": head,
            "GITHUB_STEP_SUMMARY": str(summary),
            "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""),
        },
    )
    report = summary.read_text()
    assert f"head `{head}`" in report
    assert "| Files | 1 | 2 | +1 |" in report
    assert "| Test Files | 0 | 1 | +1 |" in report
