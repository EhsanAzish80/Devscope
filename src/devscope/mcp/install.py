"""Non-destructive project-local MCP configuration installer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def install_client(root: Path, client: str, command: str = "devscope") -> tuple[Path, str]:
    """Merge a Devscope entry without replacing an existing one."""
    root = root.resolve()
    if command not in {"devscope", "uvx"}:
        raise ValueError("command must be devscope or uvx")
    args = ["mcp"] if command == "devscope" else ["devscope", "mcp"]
    if client in {"claude-code", "cursor"}:
        target = root / (".mcp.json" if client == "claude-code" else ".cursor/mcp.json")
        data: dict[str, Any] = {}
        if target.exists():
            data = json.loads(target.read_text(encoding="utf-8"))
        servers = data.setdefault("mcpServers", {})
        if "devscope" in servers:
            raise ValueError(f"Devscope already exists in {target}")
        servers["devscope"] = {"command": command, "args": args}
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        if client == "cursor":
            _write_cursor_rule(root)
        return target, json.dumps(servers["devscope"], sort_keys=True)

    target = root / ".codex/config.toml"
    existing = target.read_text(encoding="utf-8") if target.exists() else ""
    if "[mcp_servers.devscope]" in existing:
        raise ValueError(f"Devscope already exists in {target}")
    block = (
        "[mcp_servers.devscope]\n"
        f"command = {json.dumps(command)}\n"
        f"args = {json.dumps(args)}\n"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    separator = "" if not existing or existing.endswith("\n\n") else "\n"
    target.write_text(existing + separator + block, encoding="utf-8")
    return target, block.strip()


def _write_cursor_rule(root: Path) -> None:
    target = root / ".cursor/rules/devscope.mdc"
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "---\ndescription: Check local Git-history risk before finishing changes\nalwaysApply: true\n---\n"
        "Call `review_changes` before finishing a change. Before editing an unfamiliar file, "
        "call `cochange` and include established partner files when appropriate.\n",
        encoding="utf-8",
    )
