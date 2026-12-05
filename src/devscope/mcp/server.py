"""Official MCP SDK v2 stdio server."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server import MCPServer

from devscope import __version__
from devscope.mcp.tools import DevscopeTools


def build_server(root: Path) -> MCPServer[Any]:
    """Create the six-tool server for one local repository."""
    tools = DevscopeTools(root)
    server: MCPServer[Any] = MCPServer(
        "devscope",
        version=__version__,
        instructions="Local read-only Git history intelligence. No network or repository code execution.",
    )

    @server.tool(name="review_changes", structured_output=True)
    def review_changes(base: str | None = None, staged: bool = False) -> dict[str, Any]:
        """Call before committing or opening a PR to rank changed files and find missing partners."""
        return tools.review_changes(base, staged)

    @server.tool(name="cochange", structured_output=True)
    def cochange(path: str, min_support: int = 3) -> dict[str, Any]:
        """Call before editing a file to find files that usually change with it."""
        return tools.cochange(path, min_support)

    @server.tool(name="file_risk", structured_output=True)
    def file_risk(path: str) -> dict[str, Any]:
        """Call when deciding how carefully to test a file based on its local history."""
        return tools.file_risk(path)

    @server.tool(name="fix_history", structured_output=True)
    def fix_history(path: str, limit: int = 10) -> dict[str, Any]:
        """Call when investigating why a file looks unusual to inspect traced past fixes."""
        return tools.fix_history(path, limit)

    @server.tool(name="owners", structured_output=True)
    def file_owners(path: str) -> dict[str, Any]:
        """Call when choosing reviewers or someone to ask about a file."""
        return tools.owners(path)

    @server.tool(name="blast_radius", structured_output=True)
    def blast_radius(path: str) -> dict[str, Any]:
        """Call before changing a public interface to find transitive importers."""
        return tools.blast_radius(path)

    return server


def run(root: Path) -> None:
    """Run the local server over stdio."""
    build_server(root).run("stdio")
