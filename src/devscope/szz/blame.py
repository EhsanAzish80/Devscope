"""Diff and blame parsing helpers for SZZ."""

from __future__ import annotations

import re
from dataclasses import dataclass

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@")
BLAME_HEADER = re.compile(r"^([0-9a-f]{40}) (\d+) (\d+)(?: (\d+))?$")


@dataclass(frozen=True)
class BlamedLine:
    sha: str
    original_line: int
    path: str


def removed_ranges(diff: str) -> list[tuple[int, int]]:
    """Extract deleted-line ranges from a zero-context single-file diff."""
    ranges: list[tuple[int, int]] = []
    for line in diff.splitlines():
        match = HUNK.match(line)
        if not match:
            continue
        start = int(match.group(1))
        count = int(match.group(2) or "1")
        if count:
            ranges.append((start, start + count - 1))
    return ranges


def added_lines(diff: str) -> set[str]:
    """Return normalized added code, used to reject moved-only evidence."""
    return {
        line[1:].strip()
        for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++") and line[1:].strip()
    }


def parse_blame(output: str, fallback_path: str) -> list[BlamedLine]:
    """Parse line-porcelain output, retaining original file paths."""
    result: list[BlamedLine] = []
    current: BlamedLine | None = None
    for line in output.splitlines():
        header = BLAME_HEADER.match(line)
        if header:
            current = BlamedLine(header.group(1), int(header.group(2)), fallback_path)
        elif line.startswith("filename ") and current:
            current = BlamedLine(current.sha, current.original_line, line[9:])
        elif line.startswith("\t") and current:
            result.append(current)
            current = None
    return result
