"""Conservative file and line filters for SZZ evidence."""

from __future__ import annotations

from pathlib import PurePosixPath

SOURCE_EXTENSIONS = {
    ".c",
    ".cc",
    ".cpp",
    ".cs",
    ".go",
    ".h",
    ".hpp",
    ".java",
    ".js",
    ".jsx",
    ".kt",
    ".kts",
    ".m",
    ".mm",
    ".php",
    ".py",
    ".rb",
    ".rs",
    ".scala",
    ".swift",
    ".ts",
    ".tsx",
}


def is_test_path(path: str) -> bool:
    """Identify conventional test paths without substring false positives."""
    candidate = PurePosixPath(path)
    parts = {part.lower() for part in candidate.parts[:-1]}
    stem = candidate.stem.lower()
    return bool(parts & {"test", "tests", "spec", "specs", "__tests__"}) or (
        stem.startswith("test_") or stem.endswith(("_test", ".test", ".spec"))
    )


def is_source_path(path: str) -> bool:
    candidate = PurePosixPath(path)
    lowered = {part.lower() for part in candidate.parts}
    return (
        candidate.suffix.lower() in SOURCE_EXTENSIONS
        and not is_test_path(path)
        and not lowered.intersection({"docs", "doc", ".github", "vendor", "generated"})
    )


def is_ignored_line(line: str, path: str = "") -> bool:
    """Drop blank and unambiguously comment-only lines."""
    stripped = line.strip()
    if not stripped or stripped.startswith(("//", "/*", "*", "<!--")):
        return True
    if stripped == "end" or all(not character.isalnum() for character in stripped):
        return True
    return PurePosixPath(path).suffix.lower() in {".py", ".rb"} and stripped.startswith("#")
