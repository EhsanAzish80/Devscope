"""Official SDK v2 integration coverage for the local MCP surface."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from mcp import Client

from devscope.cli import cli
from devscope.index.incremental import RepositoryIndexer
from devscope.mcp.install import install_client
from devscope.mcp.server import build_server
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
    RepositoryIndexer(repo).build()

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


@pytest.mark.parametrize("client", ["claude-code", "cursor", "codex"])
def test_installers_merge_and_never_overwrite(tmp_path: Path, client: str) -> None:
    target, added = install_client(tmp_path, client)
    assert target.exists()
    assert "devscope" in target.read_text(encoding="utf-8")
    assert added
    with pytest.raises(ValueError, match="already exists"):
        install_client(tmp_path, client)


def test_staged_check_is_advisory_unless_strict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _base = mcp_repo(tmp_path)
    monkeypatch.setenv("DEVSCOPE_CACHE_DIR", str(tmp_path / "check-cache"))
    RepositoryIndexer(repo).build()
    (repo / "service.py").write_text("def value():\n    return 'staged'\n")
    git(repo, "add", "service.py")
    runner = CliRunner()
    advisory = runner.invoke(cli, ["check", str(repo), "--staged", "--format", "agent"])
    strict = runner.invoke(
        cli, ["check", str(repo), "--staged", "--format", "agent", "--strict"]
    )
    assert advisory.exit_code == 0
    assert "model.py usually changes with service.py" in advisory.output
    assert strict.exit_code == 1
