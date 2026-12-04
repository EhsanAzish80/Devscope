"""Describe repository structure and declared commands without executing them."""

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Optional

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

from devscope.config import load_config
from devscope.review import source_files


def onboarding_map(root: Path, config_path: Optional[Path] = None) -> dict[str, Any]:
    root = root.resolve()
    config = load_config(root, config_path)
    files = source_files(root, config)
    modules: Counter[str] = Counter()
    entries = []
    tests = []
    from devscope.analyzers.tests import TestDetector

    detector = TestDetector(root)
    for path in files:
        parts = Path(path).parts
        module = next(
            (package for package in config.packages if path.startswith(package + "/")),
            parts[0] if len(parts) > 1 else "(root)",
        )
        modules[module] += 1
        if detector._is_test_file(Path(path), Path(path).name.lower(), path.lower()):
            tests.append(path)
        elif Path(path).name.lower() in {
            "main.py",
            "__main__.py",
            "main.swift",
            "main.rs",
            "main.go",
            "main.kt",
            "index.js",
            "index.ts",
            "app.py",
        }:
            entries.append(
                {
                    "path": path,
                    "reason": "Conventional entry-point filename; confirm in project documentation",
                }
            )
    manifests = []
    commands = []
    warnings = []
    for package in config.packages or [""]:
        directory = root / package
        for name in (
            "package.json",
            "pyproject.toml",
            "Package.swift",
            "Cargo.toml",
            "go.mod",
            "Makefile",
            "build.gradle",
            "pom.xml",
            "requirements.txt",
        ):
            manifest = directory / name
            relative = manifest.relative_to(root).as_posix()
            if not manifest.is_file() or manifest.is_symlink() or not config.includes(relative):
                continue
            manifests.append(relative)
            try:
                if name == "package.json":
                    scripts = json.loads(manifest.read_text(encoding="utf-8")).get("scripts", {})
                    for script, command in scripts.items():
                        if isinstance(command, str):
                            commands.append(
                                {
                                    "directory": package or ".",
                                    "name": str(script),
                                    "command": command,
                                    "source": relative,
                                    "kind": "Declared package script",
                                }
                            )
                elif name == "pyproject.toml":
                    data = tomllib.loads(manifest.read_text(encoding="utf-8"))
                    for name, target in data.get("project", {}).get("scripts", {}).items():
                        commands.append(
                            {
                                "directory": package or ".",
                                "name": name,
                                "command": str(target),
                                "source": relative,
                                "kind": "Declared Python entry point (import target, not a shell command)",
                            }
                        )
                    for name, target in (
                        data.get("tool", {}).get("poetry", {}).get("scripts", {}).items()
                    ):
                        commands.append(
                            {
                                "directory": package or ".",
                                "name": name,
                                "command": str(target),
                                "source": relative,
                                "kind": "Declared Poetry entry point",
                            }
                        )
            except (ValueError, TypeError, AttributeError) as error:
                warnings.append(
                    f"Could not read declared commands in {relative}: {type(error).__name__}"
                )
    documentation = sorted(
        path.relative_to(root).as_posix()
        for path in root.iterdir()
        if path.is_file()
        and not path.is_symlink()
        and path.name.lower() in {"readme.md", "contributing.md", "makefile", "justfile"}
    )
    return {
        "schema_version": "1.0",
        "kind": "onboarding",
        "repository": root.name,
        "packages": config.packages,
        "source_files": len(files),
        "modules": dict(sorted(modules.items())),
        "entry_points": entries,
        "tests": tests,
        "manifests": manifests,
        "commands": commands,
        "documentation": documentation,
        "warnings": warnings,
        "notes": [
            "Declared commands are displayed as repository data and are never executed.",
            "Conventional entry points are suggestions, not parsed call graphs.",
            "Test-file detection does not establish that tests pass or measure coverage.",
        ],
    }
