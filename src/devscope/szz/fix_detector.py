"""Commit-message classification for likely defect fixes."""

from __future__ import annotations

import re

FIX = re.compile(
    r"\b(fix(?:e[ds])?|bug(?:fix)?|regress(?:ion)?|hotfix|crash(?:e[ds])?|revert(?:ed|s|ing)?|closes?\s+#\d+)\b",
    re.I,
)
COSMETIC = re.compile(
    r"\b(typo|lint|format(?:ting)?|style|docs?|documentation|ci|test(?:s)?\s+only)\b", re.I
)
REVERT = re.compile(r"\brevert(?:ed|s|ing)?\b", re.I)
REAL_DEFECT = re.compile(r"\b(bug(?:fix)?|regress(?:ion)?|hotfix|crash(?:e[ds])?)\b", re.I)


def is_fix_message(message: str) -> bool:
    """Return whether a commit message is a likely production defect fix."""
    subject = message.splitlines()[0] if message.splitlines() else ""
    if REVERT.search(subject):
        return True
    if not FIX.search(subject):
        return False
    return not COSMETIC.search(subject) or bool(REAL_DEFECT.search(subject))
