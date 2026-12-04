"""Evidence-based PR guidance, bounded Git history and opt-in new-issue gates."""

import hashlib
import itertools
import json
import os
import re
import sqlite3
import tempfile
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional

from devscope.analyzer import CodebaseAnalyzer
from devscope.comparison import _git, extract_snapshot
from devscope.config import ReviewConfig, load_config
from devscope.coverage import read_coverage
from devscope.graph import graph_available
from devscope.index.git_reader import GitReader
from devscope.index.incremental import RepositoryIndexer
from devscope.risk.evidence import build_evidence
from devscope.risk.features import pr_features
from devscope.risk.model import RiskModel


def source_files(
    root: Path, config: ReviewConfig, respect_gitignore: bool = True
) -> dict[str, int]:
    from devscope.analyzers.tests import TestDetector

    analyzer = CodebaseAnalyzer(root, detect_git=False, enable_intelligence=False, config=config)
    if not respect_gitignore:
        analyzer.gitignore_matcher = None
    detector = TestDetector(root)
    result = {}
    candidates: list[Path] = []
    for directory, directories, names in os.walk(root, followlinks=False):
        directories[:] = sorted(
            name
            for name in directories
            if name not in analyzer.SKIP_DIRS
            and not name.startswith(".")
            and not name.endswith(".egg-info")
            and not (Path(directory) / name).is_symlink()
        )
        candidates.extend(Path(directory) / name for name in names)
    for path in sorted(candidates):
        if (
            path.is_file()
            and not analyzer._should_skip_path(path)
            and detector._is_source_file(path)
        ):
            result[path.relative_to(root).as_posix()] = analyzer._count_lines(path)
    return result


def finding(rule: str, path: str, message: str, **evidence: Any) -> dict[str, Any]:
    return {
        "id": hashlib.sha256(f"{rule}\0{path}".encode()).hexdigest()[:24],
        "rule": rule,
        "path": path,
        "line": 1,
        "severity": "warning",
        "message": message,
        "evidence": evidence,
    }


def static_findings(files: dict[str, int], config: ReviewConfig) -> list[dict[str, Any]]:
    from devscope.analyzers.tests import TestDetector

    detector = TestDetector(Path("."))
    return [
        finding(
            "large-file",
            path,
            f"{lines} lines exceeds the configured {config.large_file_lines}-line review threshold",
            lines=lines,
            threshold=config.large_file_lines,
        )
        for path, lines in files.items()
        if lines > config.large_file_lines
        and not detector._is_test_file(Path(path), Path(path).name.lower(), path.lower())
    ]


def history(
    repo: Path, revision: str, limit: int
) -> tuple[Counter[str], Counter[tuple[str, str]], int]:
    """Count non-merge commits and co-changes; names stay NUL-delimited."""
    raw = _git(
        repo,
        "log",
        f"--max-count={limit}",
        "--no-merges",
        "--no-renames",
        "--format=commit:%H",
        "--name-only",
        "-z",
        revision,
        "--",
    )
    counts: Counter[str] = Counter()
    pairs: Counter[tuple[str, str]] = Counter()
    files: set[str] = set()
    commits = 0
    first_file = False

    def finish() -> None:
        counts.update(files)
        # Very broad commits (formatting/imports) offer weak coupling evidence.
        if len(files) <= 30:
            pairs.update(itertools.combinations(sorted(files), 2))

    for token in raw.split(b"\0"):
        if re.fullmatch(rb"commit:[0-9a-f]{40,64}", token):
            finish()
            files = set()
            commits += 1
            first_file = True
        elif token:
            if first_file and token.startswith(b"\n"):
                token = token[1:]
            first_file = False
            files.add(token.decode("utf-8", errors="replace"))
    finish()
    return counts, pairs, commits


def changed_lines(repo: Path, base: str, head: str, path: str) -> list[int]:
    diff = _git(
        repo, "diff", "--no-ext-diff", "--no-textconv", "--unified=0", base, head, "--", path
    ).decode("utf-8", errors="replace")
    lines: set[int] = set()
    for match in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", diff, re.MULTILINE):
        start, count = int(match[1]), int(match[2]) if match[2] is not None else 1
        lines.update(range(start, start + count))
    return sorted(lines)


def changed_stats(repo: Path, base: str, head: str) -> dict[str, tuple[int, int]]:
    """Read NUL-safe per-file additions and deletions for the reviewed diff."""
    raw = _git(repo, "diff", "--numstat", "--no-renames", "-z", base, head, "--")
    result: dict[str, tuple[int, int]] = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        fields = record.split(b"\t", 2)
        if len(fields) != 3:
            continue
        added, deleted, path = fields
        result[path.decode("utf-8", errors="replace")] = (
            0 if added == b"-" else int(added),
            0 if deleted == b"-" else int(deleted),
        )
    return result


def ai_provenance(repo: Path, base: str, head: str) -> dict[str, int]:
    """Count added lines from AI-trailed or bot-authored commits as context only."""
    reader = GitReader(repo)
    revisions = reader.run(repo, "rev-list", f"{base}..{head}").splitlines()
    infos = reader.commit_infos(revisions)
    changes = reader.changes_many(revisions)
    result: Counter[str] = Counter()
    trailer = re.compile(r"^Co-Authored-By:.*\b(?:Claude|Copilot|Cursor|Codex)\b", re.I | re.M)
    bot = re.compile(r"(?:\[bot\]|\bbot\b)", re.I)
    for sha, info in infos.items():
        if not (
            trailer.search(info.message)
            or bot.search(info.author_name)
            or bot.search(info.author_email)
        ):
            continue
        result.update({change.path: change.additions for change in changes.get(sha, [])})
    return dict(result)


def baseline_ids(path: Path) -> set[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(data, dict)
        or data.get("schema_version") != "1.0"
        or not isinstance(data.get("accepted"), list)
        or any(not isinstance(item, str) for item in data["accepted"])
    ):
        raise ValueError("Invalid Devscope baseline; expected schema_version 1.0 and accepted IDs")
    return set(data["accepted"])


def create_baseline(root: Path, config_path: Optional[Path] = None) -> dict[str, Any]:
    config = load_config(root, config_path)
    findings = static_findings(source_files(root, config), config)
    return {
        "schema_version": "1.0",
        "accepted": sorted(item["id"] for item in findings),
        "findings": findings,
    }


def review_repository(
    repo: Path,
    base: str,
    head: str = "HEAD",
    config_path: Optional[Path] = None,
    packages: tuple[str, ...] = (),
    coverage_path: Optional[Path] = None,
    coverage_commit: Optional[str] = None,
    coverage_root: Optional[str] = None,
    baseline_path: Optional[Path] = None,
) -> dict[str, Any]:
    repo = repo.resolve()
    root = Path(_git(repo, "rev-parse", "--show-toplevel").decode().strip()).resolve()
    if repo != root:
        raise ValueError(
            "Review path must be the repository root; use --package for subdirectories"
        )
    if _git(repo, "rev-parse", "--is-shallow-repository").strip() == b"true":
        raise ValueError("Review requires full Git history; fetch with --unshallow")

    def resolve(ref: str) -> str:
        return (
            _git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
            .decode()
            .strip()
        )

    target, head_sha = resolve(base), resolve(head)
    branch_point = _git(repo, "merge-base", target, head_sha).decode().strip()
    with tempfile.TemporaryDirectory(prefix="devscope-review-") as directory:
        temporary = Path(directory)
        before, after, policy = temporary / "base", temporary / "head", temporary / "policy"
        for snapshot_dir, sha in ((before, branch_point), (after, head_sha), (policy, target)):
            snapshot_dir.mkdir()
            extract_snapshot(repo, sha, snapshot_dir)
        # The PR cannot weaken its own gate by changing config/baseline files.
        config = load_config(policy, config_path)
        if packages:
            from devscope.config import read_config

            selected = read_config({"packages": list(packages)}).packages
            if config.packages and any(
                not any(p == allowed or p.startswith(allowed + "/") for allowed in config.packages)
                for p in selected
            ):
                raise ValueError("Selected package is outside configured package scopes")
            config = replace(config, packages=selected)
        for package in config.packages:
            if not (after / package).is_dir() and not (before / package).is_dir():
                raise ValueError(f"Configured package is absent from both revisions: {package}")
        before_files, head_files = (
            source_files(before, config, respect_gitignore=False),
            source_files(after, config, respect_gitignore=False),
        )
        old = {item["id"] for item in static_findings(before_files, config)}
        accepted_file = (
            baseline_path if baseline_path is not None else policy / ".devscope-baseline.json"
        )
        accepted = baseline_ids(accepted_file) if accepted_file.exists() else set()
        if baseline_path is not None and not baseline_path.exists():
            raise ValueError("Baseline file does not exist")
        findings = static_findings(head_files, config)
        changed = [
            name.decode("utf-8", errors="replace")
            for name in _git(
                repo, "diff", "--name-only", "--no-renames", "-z", branch_point, head_sha, "--"
            ).split(b"\0")
            if name
        ]
        _churn, _pairs, commits = history(repo, target, config.history_limit)
        warnings: list[str] = []
        coverage: dict[str, Any] = {"available": False}
        coverage_files: dict[str, dict[str, Any]] = {}
        if coverage_path is not None:
            if coverage_commit is None or resolve(coverage_commit) != head_sha:
                raise ValueError(
                    "Supply --coverage-commit matching the reviewed head; coverage must be generated for that commit"
                )
            imported = read_coverage(coverage_path, coverage_root or str(repo))
            covered = uncovered = unknown = 0
            for path in changed:
                if path not in head_files:
                    continue
                added = changed_lines(repo, branch_point, head_sha, path)
                data = imported.get(path, {})
                missed = [line for line in added if line in data and not data[line]]
                hit = sum(1 for line in added if data.get(line) is True)
                missing = sum(1 for line in added if line not in data)
                coverage_files[path] = {
                    "covered": hit,
                    "uncovered": missed,
                    "unmapped_added_lines": missing,
                }
                covered += hit
                uncovered += len(missed)
                unknown += missing
                if missed:
                    item = finding(
                        "uncovered-added-lines",
                        path,
                        f"{len(missed)} added executable lines have zero hits in the supplied report",
                        uncovered_lines=missed,
                    )
                    item["line"] = missed[0]
                    findings.append(item)
            total = covered + uncovered
            coverage = {
                "available": True,
                "commit": head_sha,
                "covered": covered,
                "uncovered": uncovered,
                "unmapped_added_lines": unknown,
                "percent": round(100 * covered / total, 1) if total else None,
            }
            if not total:
                warnings.append(
                    "No added executable lines matched the coverage report; coverage is unknown, not 100%."
                )
        for item in findings:
            item["status"] = (
                "accepted"
                if item["id"] in accepted
                else "existing"
                if item["id"] in old and item["rule"] != "uncovered-added-lines"
                else "new"
            )
        stats = changed_stats(repo, branch_point, head_sha)
        ai_lines = ai_provenance(repo, branch_point, head_sha)
        author_email = _git(repo, "show", "-s", "--format=%aE", head_sha).decode().strip()
        indexed = RepositoryIndexer(repo, ref=target).build()
        ranked: list[tuple[str, Any, Any]] = []
        changed_set = set(changed)
        with sqlite3.connect(indexed.path) as database:
            landed = database.execute(
                "SELECT landed_at FROM commits WHERE sha = ?", (target,)
            ).fetchone()
            if landed is None:
                raise ValueError("Target revision is outside the indexed history window")
            as_of = int(landed[0]) + 1
            model = RiskModel()
            for path in changed:
                if path not in head_files:
                    continue
                additions, deletions = stats.get(path, (0, 0))
                coverage_item = coverage_files.get(path)
                uncovered_count: Optional[int] = (
                    len(coverage_item["uncovered"]) if coverage_item is not None else None
                )
                features = pr_features(
                    database,
                    path,
                    author_email,
                    changed_set,
                    additions,
                    deletions,
                    as_of=as_of,
                    uncovered=uncovered_count,
                    graph_enabled=graph_available(),
                )
                ranked.append((path, features, model.score(features)))
            ranked.sort(key=lambda item: (-item[2].risk, item[0]))
            risk_files = [
                build_evidence(
                    database,
                    path,
                    features,
                    scored,
                    changed_set,
                    as_of=as_of,
                    rank=rank,
                    ai_authored_lines=ai_lines.get(path, 0),
                    additions=stats.get(path, (0, 0))[0],
                    deletions=stats.get(path, (0, 0))[1],
                )
                for rank, (path, features, scored) in enumerate(ranked, 1)
            ]

        checklist: list[dict[str, Any]] = []
        risk_by_path = {item["path"]: item for item in risk_files}
        for path in changed:
            if path not in head_files:
                continue
            issues = [item for item in findings if item["path"] == path]
            risk_item = risk_by_path[path]
            checklist.append(
                {
                    "path": path,
                    "line": min(changed_lines(repo, branch_point, head_sha, path) or [1]),
                    "lines": head_files[path],
                    "risk": risk_item["risk"],
                    "rank": risk_item["rank"],
                    "calibration": risk_item["calibration"],
                    "evidence": risk_item["evidence"],
                    "context": risk_item["context"],
                    "recent_commits": 0,
                    "related_files": [],
                    "findings": issues,
                    "coverage": coverage_files.get(path),
                    "priority": risk_item["risk"],
                }
            )
        checklist.sort(key=lambda item: (item["rank"], item["path"]))
        package_summary = [
            {
                "package": package,
                "source_files": sum(path.startswith(package + "/") for path in head_files),
                "changed_source_files": sum(
                    item["path"].startswith(package + "/") for item in checklist
                ),
                "new_warnings": sum(
                    item["path"].startswith(package + "/") and item["status"] == "new"
                    for item in findings
                ),
            }
            for package in config.packages
        ]
        return {
            "schema_version": 2,
            "kind": "review",
            "target_commit": target,
            "base_commit": branch_point,
            "head_commit": head_sha,
            "history": {
                "commits_analyzed": commits,
                "limit": config.history_limit,
                "revision": target,
            },
            "packages": config.packages,
            "package_summary": package_summary,
            "risk_files": risk_files,
            "model": {"fitted": model.fitted},
            "changed_source_files": len(checklist),
            "checklist": checklist[: config.checklist_limit],
            "findings": findings,
            "new_warnings": sum(item["status"] == "new" for item in findings),
            "coverage": coverage,
            "warnings": warnings,
            "notes": [
                "Risk v2 uses the repository's point-in-time history before the target revision.",
                "Test-file proximity is not measured coverage.",
                "Policy and default baseline come from the target commit; renames are treated as remove/add.",
                "Co-change evidence ignores commits touching more than 30 files.",
                "Snapshots omit symlinks and submodules; tracked files remain visible despite ignore/archive attributes.",
            ],
        }
