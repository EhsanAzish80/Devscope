"""Tree-sitter-backed import extraction for supported source languages."""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

LANGUAGES = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".go": "go",
    ".swift": "swift",
    ".rs": "rust",
}
IMPORT_NODES = {
    "python": {"import_statement", "import_from_statement"},
    "javascript": {"import_statement", "export_statement", "call_expression"},
    "typescript": {"import_statement", "export_statement", "call_expression"},
    "tsx": {"import_statement", "export_statement", "call_expression"},
    "go": {"import_spec"},
    "swift": {"import_declaration"},
    "rust": {"use_declaration", "extern_crate_declaration"},
}


def _provider() -> Any | None:
    try:
        from tree_sitter_language_pack import get_parser
    except ImportError:
        return None
    return get_parser


def graph_available() -> bool:
    """Return whether the optional graph parser extra is installed."""
    return _provider() is not None


def _walk(node: Any) -> list[Any]:
    result = [node]
    for child in node.children:
        result.extend(_walk(child))
    return result


def _module_candidates(path: str, module: str) -> list[str]:
    current = PurePosixPath(path).parent
    cleaned = module.strip("'\"; ")
    if cleaned.startswith("."):
        relative = current.joinpath(cleaned).as_posix()
    else:
        relative = cleaned.replace("::", "/").replace(".", "/")
    relative = re.sub(r"/+", "/", relative).lstrip("./")
    parts = [part for part in relative.split("/") if part]
    candidates = [relative, f"{relative}/index", f"{relative}/__init__"]
    if parts:
        candidates.append(parts[-1])
    if parts and parts[0] in {"crate", "self", "super"}:
        candidates.extend("/".join(parts[1:end]) for end in range(len(parts), 1, -1))
    return candidates


def _resolve(path: str, module: str, known_paths: set[str]) -> str | None:
    extensions = tuple(LANGUAGES)
    for candidate in _module_candidates(path, module):
        for known in known_paths:
            stem = known
            for extension in extensions:
                if stem.endswith(extension):
                    stem = stem[: -len(extension)]
                    break
            if stem == candidate or stem.endswith("/" + candidate):
                return known
    return None


def import_edges(path: str, source: str, known_paths: set[str]) -> set[str]:
    """Return repository paths imported by ``path`` using its syntax tree."""
    language = LANGUAGES.get(PurePosixPath(path).suffix.lower())
    get_parser = _provider()
    if language is None or get_parser is None or not source:
        return set()
    tree = get_parser(language).parse(source.encode("utf-8"))
    modules: set[str] = set()
    data = source.encode("utf-8")
    for node in _walk(tree.root_node):
        if node.type not in IMPORT_NODES[language]:
            continue
        text = data[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
        quoted = re.findall(r"['\"]([^'\"]+)['\"]", text)
        modules.update(quoted)
        if language == "python":
            match = re.search(r"(?:from|import)\s+([.\w]+)", text)
            if match:
                modules.add(match.group(1))
        elif language == "swift":
            match = re.search(r"\bimport\s+(?:\w+\s+)?([\w.]+)", text)
            if match:
                modules.add(match.group(1))
        elif language == "rust":
            match = re.search(r"\b(?:use|crate)\s+([\w:]+)", text)
            if match:
                modules.add(match.group(1))
    return {target for module in modules if (target := _resolve(path, module, known_paths))}
