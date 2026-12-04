"""Compare committed snapshots without checking out or executing repository code."""

import io
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from devscope.analyzer import CodebaseAnalyzer
from devscope.models import AnalysisResult


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def extract_snapshot(repo: Path, revision: str, destination: Path) -> None:
    """Read committed regular blobs directly; archive attributes cannot hide files."""
    entries = _git(repo, "ls-tree", "-r", "-z", "--full-tree", revision)
    blobs: dict[bytes, list[Path]] = {}
    for entry in entries.split(b"\0"):
        if not entry:
            continue
        metadata, name = entry.split(b"\t", 1)
        mode, kind, object_id = metadata.split()
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            continue
        relative = Path(name.decode("utf-8", errors="surrogateescape"))
        target = (destination / relative).resolve()
        if destination.resolve() not in target.parents or any(
            part.lower() == ".git" for part in relative.parts
        ):
            raise ValueError("Snapshot contains an unsafe path")
        blobs.setdefault(object_id, []).append(target)
    if not blobs:
        return
    output = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "--batch"],
        input=b"".join(object_id + b"\n" for object_id in blobs),
        check=True,
        capture_output=True,
    ).stdout
    stream = io.BytesIO(output)
    for object_id, paths in blobs.items():
        header = stream.readline().split()
        if len(header) != 3 or header[0] != object_id or header[1] != b"blob":
            raise ValueError("Invalid Git blob response")
        size = int(header[2])
        content = stream.read(size)
        if len(content) != size or stream.read(1) != b"\n":
            raise ValueError("Truncated Git blob response")
        for target in paths:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)


def _snapshot(repo: Path, revision: str, destination: Path) -> AnalysisResult:
    extract_snapshot(repo, revision, destination)
    analyzer = CodebaseAnalyzer(destination, detect_git=False, max_hotspots=sys.maxsize)
    analyzer.gitignore_matcher = None
    return analyzer.analyze()


def compare_results(base: AnalysisResult, head: AnalysisResult) -> dict[str, Any]:
    """Return explicit before/after values; positive deltas mean larger, not better."""
    metrics: dict[str, Any] = {}
    values = {
        "files": (base.total_files, head.total_files),
        "lines": (base.total_lines, head.total_lines),
    }
    if base.test_metrics and head.test_metrics:
        values["test_files"] = (
            base.test_metrics.test_file_count,
            head.test_metrics.test_file_count,
        )
        values["source_files"] = (
            base.test_metrics.source_file_count,
            head.test_metrics.source_file_count,
        )
    for name, (before, after) in values.items():
        metrics[name] = {"base": before, "head": after, "delta": after - before}
    before_areas = {area.file_path: area for area in base.hotspots}
    after_areas = {area.file_path: area for area in head.hotspots}
    areas = []
    for path in sorted(before_areas.keys() | after_areas.keys()):
        before_area = before_areas.get(path)
        after_area = after_areas.get(path)
        if before_area == after_area:
            continue
        areas.append(
            {
                "file_path": path,
                "status": "added"
                if before_area is None
                else "removed"
                if after_area is None
                else "changed",
                "base_reason": before_area.reason if before_area else None,
                "head_reason": after_area.reason if after_area else None,
                "base_lines": before_area.lines_of_code if before_area else None,
                "head_lines": after_area.lines_of_code if after_area else None,
            }
        )
    return {"metrics": metrics, "review_areas": areas}


def compare_revisions(repo: Path, base: str, head: str = "HEAD") -> dict[str, Any]:
    """Compare a PR head against its merge base with the supplied target ref."""
    base_sha = (
        _git(repo, "rev-parse", "--verify", "--end-of-options", base + "^{commit}").decode().strip()
    )
    head_sha = (
        _git(repo, "rev-parse", "--verify", "--end-of-options", head + "^{commit}").decode().strip()
    )
    merge_base = _git(repo, "merge-base", base_sha, head_sha).decode().strip()
    with tempfile.TemporaryDirectory(prefix="devscope-") as directory:
        root = Path(directory)
        base_dir, head_dir = root / "base", root / "head"
        base_dir.mkdir()
        head_dir.mkdir()
        result = compare_results(
            _snapshot(repo, merge_base, base_dir), _snapshot(repo, head_sha, head_dir)
        )
    return {
        "schema_version": "1.0",
        "target_commit": base_sha,
        "base_commit": merge_base,
        "head_commit": head_sha,
        **result,
    }


def comparison_markdown(result: dict[str, Any]) -> str:
    """Produce a portable report for PR comments or job summaries."""
    lines = [
        "## Devscope PR comparison",
        "",
        f"Merge base `{result['base_commit']}` → head `{result['head_commit']}`",
        "",
        "| Metric | Base | Head | Delta |",
        "| --- | ---: | ---: | ---: |",
    ]
    for name, metric in result["metrics"].items():
        lines.append(
            f"| {name.replace('_', ' ').title()} | {metric['base']} | {metric['head']} | {metric['delta']:+} |"
        )
    lines.extend(["", "### Changed review areas", ""])
    for area in result["review_areas"]:
        path = (
            area["file_path"]
            .replace("`", "&#96;")
            .replace("<", "&lt;")
            .replace("\n", " ")
            .replace("\r", " ")
        )
        lines.append(f"- {area['status'].title()}: `{path}`")
        for side in ("base", "head"):
            reason = area[f"{side}_reason"]
            if reason is not None:
                lines.append(f"  - {side.title()}: {area[f'{side}_lines']} lines; {reason}")
    if not result["review_areas"]:
        lines.append("No changed review areas detected.")
    lines.extend(
        [
            "",
            "Advisory heuristics, not defect predictions or code coverage. Committed snapshots only; git activity, symlinks and submodules are excluded.",
        ]
    )
    return "\n".join(lines)
