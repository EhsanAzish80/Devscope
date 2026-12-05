"""Official SDK v2 integration coverage for the local MCP surface."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from click.testing import CliRunner
from mcp import Client

from devscope.cli import cli, main
from devscope.index.incremental import RepositoryIndexer
from devscope.mcp.install import install_client
from devscope.mcp.server import build_server
from devscope.mcp.tools import DevscopeTools
from tests.test_comparison import commit, git


def mcp_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "MCP Test")
    git(repo, "config", "user.email", "mcp@example.com")
    (repo / "service.py").write_text("def value():\n    return 'bad'\n")
    (repo / "model.py").write_text("VALUE = 1\n")
    commit(repo, "initial feature")
    for number in range(2, 5):
        (repo / "service.py").write_text(
            f"def value():\n    return 'bad'\n\nCOUNT = {number}\n"
        )
        (repo / "model.py").write_text(f"VALUE = {number}\n")
        commit(repo, f"paired update {number}")
    (repo / "service.py").write_text("def value():\n    return 'good'\n\nCOUNT = 4\n")
    commit(repo, "fix service bug")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-c", "feature")
    (repo / "service.py").write_text(
        "def value():\n    return 'good'\n\nCOUNT = 5\nEXTRA = True\n"
    )
    commit(repo, "feature change")
    return repo, base


def test_all_mcp_tools_through_in_memory_sdk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base = mcp_repo(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cache"))
    RepositoryIndexer(repo, ref="main").build()

    async def exercise() -> None:
        async with Client(build_server(repo)) as client:
            listed = await client.list_tools()
            assert {tool.name for tool in listed.tools} == {
                "review_changes",
                "cochange",
                "file_risk",
                "fix_history",
                "owners",
                "blast_radius",
            }
            assert all((tool.description or "").count(".") == 1 for tool in listed.tools)
            calls = (
                ("review_changes", {"base": base}),
                ("cochange", {"path": "service.py"}),
                ("file_risk", {"path": "service.py"}),
                ("fix_history", {"path": "service.py"}),
                ("owners", {"path": "service.py"}),
                ("blast_radius", {"path": "service.py"}),
            )
            for name, arguments in calls:
                result = await client.call_tool(name, arguments)
                payload = result.structured_content
                assert isinstance(payload, dict)
                assert list(payload)[0] == "summary"
                assert len(json.dumps(payload)) < 8_000

            facts = (await client.call_tool("file_risk", {"path": "service.py"})).structured_content
            assert "risk" not in facts
            assert "risk_score" not in facts
            assert "risk" not in json.dumps(facts)

            review = (await client.call_tool("review_changes", {})).structured_content
            assert "rank" not in json.dumps(review)
            assert "risk" not in json.dumps(review)
            assert list(review)[1] == "missing_partners"

    asyncio.run(exercise())


def test_cold_mcp_call_returns_index_building(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _base = mcp_repo(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "cold-cache"))

    async def exercise() -> None:
        async with Client(build_server(repo)) as client:
            result = await client.call_tool("owners", {"path": "service.py"})
            assert result.structured_content["status"] == "index_building"

    asyncio.run(exercise())


def test_all_tools_share_the_default_base_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base = mcp_repo(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "one-ref-cache"))
    RepositoryIndexer(repo, ref="main").build()
    tools = DevscopeTools(repo)
    refs: list[str] = []
    original = tools.index.ensure

    def tracked(ref: str = "HEAD") -> dict[str, object]:
        refs.append(ref)
        return original(ref)

    monkeypatch.setattr(tools.index, "ensure", tracked)
    assert tools.cochange("service.py")["path"] == "service.py"
    assert tools.review_changes(base)["base"] == base
    assert tools.owners("service.py")["path"] == "service.py"
    assert refs
    assert set(refs) == {"main"}


@pytest.mark.parametrize("client", ["claude-code", "cursor", "codex"])
def test_installers_merge_and_never_overwrite(tmp_path: Path, client: str) -> None:
    target, added = install_client(tmp_path, client)
    assert target.exists()
    assert "devscope" in target.read_text(encoding="utf-8")
    assert str(tmp_path) not in target.read_text(encoding="utf-8")
    assert '"command": "devscope"' in added or 'command = "devscope"' in added
    assert added
    with pytest.raises(ValueError, match="already exists"):
        install_client(tmp_path, client)


@pytest.mark.parametrize("client", ["claude-code", "cursor", "codex"])
def test_installers_support_portable_uvx_command(tmp_path: Path, client: str) -> None:
    target, added = install_client(tmp_path, client, "uvx")
    assert "uvx" in target.read_text(encoding="utf-8")
    assert "devscope" in added
    assert str(tmp_path) not in added


def test_worktree_check_uses_claude_stop_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _base = mcp_repo(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "check-cache"))
    RepositoryIndexer(repo, ref="main").build()
    (repo / "service.py").write_text("def value():\n    return 'unstaged'\n")
    (repo / "untracked.py").write_text("NEW = True\n")
    assert DevscopeTools(repo).working_tree_paths() == {"service.py", "untracked.py"}
    runner = CliRunner()
    advisory = runner.invoke(
        cli,
        ["check", str(repo), "--format", "claude-stop"],
        input=json.dumps({"stop_hook_active": False}),
    )
    strict = runner.invoke(
        cli,
        ["check", str(repo), "--format", "claude-stop", "--strict"],
        input=json.dumps({"stop_hook_active": False}),
    )
    assert advisory.exit_code == 0
    output = json.loads(advisory.output)
    assert output["hookSpecificOutput"]["hookEventName"] == "Stop"
    assert "model.py usually changes with service.py" in output["hookSpecificOutput"]["additionalContext"]
    assert strict.exit_code == 2
    assert strict.stdout == ""
    assert "model.py usually changes with service.py" in strict.stderr

    repeated = runner.invoke(
        cli,
        ["check", str(repo), "--strict"],
        input=json.dumps({"stop_hook_active": True}),
    )
    assert repeated.exit_code == 0
    assert repeated.stderr == ""
    repeated_output = json.loads(repeated.stdout)
    assert repeated_output["hookSpecificOutput"]["hookEventName"] == "Stop"


def test_worktree_check_is_silent_without_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _base = mcp_repo(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "silent-cache"))
    RepositoryIndexer(repo, ref="main").build()
    result = CliRunner().invoke(cli, ["check", str(repo)])
    assert result.exit_code == 0
    assert result.output == ""


def test_check_is_silent_outside_git_and_accepts_legacy_format(tmp_path: Path) -> None:
    runner = CliRunner()
    outside = runner.invoke(cli, ["check", str(tmp_path)])
    legacy = runner.invoke(cli, ["check", str(tmp_path), "--format", "agent"])
    assert outside.exit_code == 0
    assert outside.output == ""
    assert legacy.exit_code == 0
    assert legacy.output == ""


def test_check_usage_errors_fail_open(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["devscope", "check", "--format"])
    main()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_check_does_not_wait_for_open_unwritten_stdin(tmp_path: Path) -> None:
    started = time.monotonic()
    process = subprocess.Popen(
        [sys.executable, "-m", "devscope.cli", "check", str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.wait(timeout=5) == 0
        assert time.monotonic() - started < 5
        assert process.stdout is not None
        assert process.stderr is not None
        assert process.stdout.read() == ""
        assert process.stderr.read() == ""
    finally:
        if process.stdin is not None:
            process.stdin.close()
        if process.poll() is None:
            process.kill()
