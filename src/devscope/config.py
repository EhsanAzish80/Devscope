"""Validated, repository-local settings shared by scans and reviews."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path, PurePosixPath
from typing import Any

import pathspec
from pathspec.patterns.gitignore.basic import GitIgnoreBasicPattern


@dataclass
class ReviewConfig:
    exclude: list[str] = field(default_factory=list)
    packages: list[str] = field(default_factory=list)
    large_file_lines: int = 500
    history_limit: int = 200
    checklist_limit: int = 10

    @cached_property
    def matcher(self) -> pathspec.PathSpec[GitIgnoreBasicPattern]:
        return pathspec.PathSpec.from_lines("gitignore", self.exclude)

    def includes(self, relative: str) -> bool:
        path = relative.replace("\\", "/")
        if self.packages and not any(
            path == package or path.startswith(package + "/") for package in self.packages
        ):
            return False
        return not self.matcher.match_file(path)


def read_config(data: dict[str, Any]) -> ReviewConfig:
    allowed = {"exclude", "packages", "large_file_lines", "history_limit", "checklist_limit"}
    if set(data) - allowed:
        raise ValueError(f"Unknown Devscope settings: {', '.join(sorted(set(data) - allowed))}")
    for key in ("exclude", "packages"):
        if key in data and (
            not isinstance(data[key], list)
            or any(not isinstance(item, str) or not item for item in data[key])
        ):
            raise ValueError(f"{key} must be a list of nonempty strings")
    for key, maximum in (
        ("large_file_lines", 1000000),
        ("history_limit", 2000),
        ("checklist_limit", 100),
    ):
        if key in data and (type(data[key]) is not int or not 1 <= data[key] <= maximum):
            raise ValueError(f"{key} must be an integer between 1 and {maximum}")
    for package in data.get("packages", []):
        if (
            PurePosixPath(package).is_absolute()
            or ".." in PurePosixPath(package).parts
            or "\\" in package
            or package in (".", "")
            or ":" in package
        ):
            raise ValueError("packages must contain repository-relative directory paths")
    data = dict(data)
    data["packages"] = [PurePosixPath(package).as_posix() for package in data.get("packages", [])]
    if "." in data["packages"]:
        raise ValueError("Use an empty packages list to select the whole repository")
    return ReviewConfig(**data)


def load_config(root: Path, explicit: Path | None = None) -> ReviewConfig:
    path = explicit if explicit is not None else root / ".devscope.json"
    if not path.exists() and explicit is None:
        return ReviewConfig()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Devscope configuration must be a JSON object")
    return read_config(data)
