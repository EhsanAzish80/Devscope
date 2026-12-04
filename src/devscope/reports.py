"""Portable review/onboarding reports with safe source links and offline HTML."""

import html
import json
from typing import Any, Optional
from urllib.parse import quote, urlparse


def text(value: Any) -> str:
    return html.escape(str(value).replace("\n", " ").replace("\r", " "))


def code(value: Any) -> str:
    """A Markdown code span whose delimiter cannot be closed by repository text."""
    import re

    raw = str(value).replace("\n", " ").replace("\r", " ")
    delimiter = "`" * (1 + max((len(run) for run in re.findall(r"`+", raw)), default=0))
    return f"{delimiter} {raw} {delimiter}"


def source_link(repo_url: Optional[str], commit: str, path: str, line: int = 1) -> Optional[str]:
    if not repo_url:
        return None
    parsed = urlparse(repo_url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "github.com"
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or len(parsed.path.strip("/").split("/")) != 2
    ):
        raise ValueError(
            "--repo-url must be an HTTPS GitHub repository URL without credentials or query parameters"
        )
    return f"{repo_url.rstrip('/').removesuffix('.git')}/blob/{quote(commit, safe='')}/{quote(path, safe='/')}#L{line}"


def report_markdown(report: dict[str, Any], repo_url: Optional[str] = None) -> str:
    if report["kind"] == "onboarding":
        lines = [f"## Devscope onboarding: {code(report['repository'])}", "", "### Modules", ""]
        lines += [
            f"- {code(name)}: {count} source files" for name, count in report["modules"].items()
        ]
        lines += ["", "### Entry-point candidates", ""]
        lines += [
            f"- {code(entry['path'])}: {text(entry['reason'])}" for entry in report["entry_points"]
        ] or ["None detected."]
        lines += ["", "### Declared commands and entry points", ""]
        lines += [
            f"- {code(command['directory'])} / {code(command['name'])}: {code(command['command'])} ({text(command['kind'])}; from {code(command['source'])})"
            for command in report["commands"]
        ] or ["None detected. Read the project documentation."]
        for label, field in (
            ("Dependency manifests", "manifests"),
            ("Test files", "tests"),
            ("Documentation", "documentation"),
        ):
            lines += ["", f"### {label}", ""]
            lines += [f"- {code(path)}" for path in report[field]] or ["None detected."]
    else:
        lines = [
            "## Devscope review checklist",
            "",
            f"Merge base `{report['base_commit']}` → head `{report['head_commit']}`",
            "",
            f"**{report['new_warnings']} new warnings** · {report['changed_source_files']} changed source files · {report['history']['commits_analyzed']} target-history commits analyzed",
            "",
        ]
        for index, item in enumerate(report["checklist"], 1):
            link = source_link(repo_url, report["head_commit"], item["path"], item["line"])
            label = f"{code(item['path'])}"
            if link:
                label = f"[{label}]({link})"
            lines += [
                f"### {index}. {label}",
                "",
                f"{item['lines']} lines · touched in {item['recent_commits']} analyzed target-history commits",
                "",
            ]
            if item["findings"]:
                lines += [
                    f"- **{finding['status']} / {finding['rule']}**: {text(finding['message'])}"
                    for finding in item["findings"]
                ]
            else:
                lines.append(
                    "- Inspect the changed behavior and its tests; no configured warning was triggered."
                )
            for related in item["related_files"]:
                lines.append(
                    f"- Check interactions with {code(related['path'])} ({related['cochanges']} observed co-changes)."
                )
            lines.append("")
        if not report["checklist"]:
            lines += ["No changed source files in the selected scope.", ""]
        coverage = report["coverage"]
        if coverage["available"]:
            percent = f"{coverage['percent']}%" if coverage["percent"] is not None else "unknown"
            lines += [
                "### Supplied patch coverage",
                "",
                f"{percent} of mapped added executable lines covered; {coverage['uncovered']} zero-hit lines; {coverage['unmapped_added_lines']} added lines absent from the report (may include non-executable lines).",
                "",
            ]
        else:
            lines += ["Coverage: not supplied; test-file counts are not coverage.", ""]
        lines += [
            "### History-aware hotspots",
            "",
            "Ranked by file lines × observed target-history commits (an attention heuristic).",
            "",
        ]
        lines += [
            f"- {code(item['path'])}: {item['lines']} lines × {item['recent_commits']} commits"
            for item in report.get("history_hotspots", [])
        ]
        lines += ["", "### Package summary", ""]
        lines += [
            f"- {code(item['package'])}: {item['source_files']} source files, {item['changed_source_files']} changed, {item['new_warnings']} new warnings"
            for item in report.get("package_summary", [])
        ] or ["Whole repository selected."]
        lines += ["", "### All configured findings", ""]
        lines += [
            f"- **{finding['status']}** {code(finding['path'])}: {text(finding['message'])}"
            for finding in report["findings"]
        ] or ["None."]
    lines += ["", "### Interpretation", ""]
    lines += [f"- {text(note)}" for note in report.get("notes", []) + report.get("warnings", [])]
    if report.get("demo"):
        lines = [
            "> **Demo — synthetic data.** No repository was scanned and no tests were executed.",
            "",
        ] + lines
    return "\n".join(lines)


def report_html(report: dict[str, Any], repo_url: Optional[str] = None) -> str:
    title = "PR review" if report["kind"] == "review" else "Repository onboarding"
    if report.get("demo"):
        title = "Demo · " + title
    cards = []
    if report["kind"] == "review":
        subtitle = f"{report['new_warnings']} new warnings · {report['changed_source_files']} changed source files"
        for item in report["checklist"]:
            link = source_link(repo_url, report["head_commit"], item["path"], item["line"])
            label = text(item["path"])
            if link:
                label = f'<a href="{html.escape(link, quote=True)}">{label}</a>'
            details = "".join(
                f"<li><b>{text(finding['status'])} · {text(finding['rule'])}</b>: {text(finding['message'])}</li>"
                for finding in item["findings"]
            )
            details += "".join(
                f"<li>Review interactions with <code>{text(other['path'])}</code> ({other['cochanges']} co-changes)</li>"
                for other in item["related_files"]
            )
            cards.append(
                f'<article class="item"><h2>{label}</h2><p>{item["lines"]} lines · {item["recent_commits"]} target-history commits</p><ul>{details or "<li>No configured warning; review behavior and tests.</li>"}</ul></article>'
            )
        coverage = report["coverage"]
        if coverage["available"]:
            percent = f"{coverage['percent']}%" if coverage["percent"] is not None else "unknown"
            cards.append(
                f'<article class="item"><h2>Supplied patch coverage</h2><p>{percent} of mapped added executable lines · {coverage["uncovered"]} zero-hit · {coverage["unmapped_added_lines"]} unmapped added lines</p></article>'
            )
        else:
            cards.append(
                '<article class="item"><h2>Coverage not supplied</h2><p>Test-file counts are not coverage.</p></article>'
            )
        hotspots = "".join(
            f"<li><code>{text(item['path'])}</code>: {item['lines']} lines × {item['recent_commits']} target-history commits</li>"
            for item in report.get("history_hotspots", [])
        )
        cards.append(
            f'<article class="item"><h2>History-aware hotspots</h2><p>Ranked by lines × observed commits; review heuristics, not defect predictions.</p><ul>{hotspots}</ul></article>'
        )
        table = "".join(
            f'<tr class="item"><td>{text(f["status"])}</td><td><code>{text(f["path"])}</code></td><td>{text(f["rule"])}</td><td>{text(f["message"])}</td></tr>'
            for f in report["findings"]
        )
        body = (
            "".join(cards)
            + f"<h2>All configured findings</h2><table><thead><tr><th>Status</th><th>File</th><th>Rule</th><th>Evidence</th></tr></thead><tbody>{table}</tbody></table>"
        )
    else:
        subtitle = f"{report['source_files']} source files · {len(report['modules'])} modules"
        for label, key in (
            ("Modules", "modules"),
            ("Entry-point candidates", "entry_points"),
            ("Declared commands (never executed)", "commands"),
            ("Dependency manifests", "manifests"),
            ("Test files", "tests"),
            ("Documentation", "documentation"),
        ):
            cards.append(
                f'<article class="item"><h2>{label}</h2><pre>{html.escape(json.dumps(report[key], indent=2, ensure_ascii=True))}</pre></article>'
            )
        body = "".join(cards)
    notes = "".join(
        f"<li>{text(note)}</li>" for note in report.get("notes", []) + report.get("warnings", [])
    )
    data = html.escape(json.dumps(report, indent=2, ensure_ascii=True))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Devscope · {title}</title>
<style>body{{margin:0;background:#f4f7fb;color:#172338;font:16px/1.6 system-ui,sans-serif}}header{{background:#142a40;color:white;padding:36px max(24px,calc((100vw - 1080px)/2))}}header span{{color:#8fe2cd}}h1{{margin:.3em 0}}main{{max-width:1080px;margin:auto;padding:24px}}article,details{{background:white;border:1px solid #dce4ed;border-radius:12px;padding:20px;margin:16px 0}}h2{{font-size:19px;overflow-wrap:anywhere}}input{{font:inherit;padding:12px;width:min(90%,500px);border:1px solid #aab9c8;border-radius:8px}}a{{color:#086f74}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px}}table{{width:100%;border-collapse:collapse;background:white}}th,td{{text-align:left;border-bottom:1px solid #dce4ed;padding:12px;overflow-wrap:anywhere}}code{{overflow-wrap:anywhere}}[hidden]{{display:none}}@media(max-width:600px){{table{{font-size:12px}}th,td{{padding:5px}}}}</style></head>
<body><header><span>{"DEVSCOPE / SYNTHETIC DEMO" if report.get("demo") else "DEVSCOPE / LOCAL REPORT"}</span><h1>{title}</h1><p>{subtitle}</p></header><main><label for="filter">Filter files and evidence</label><br><input id="filter" type="search" placeholder="Search this report…">{body}<h2>Interpretation</h2><ul>{notes}</ul><details><summary>Complete report data, including coverage and revision provenance</summary><pre>{data}</pre></details></main>
<script>document.getElementById('filter').addEventListener('input',function(){{const q=this.value.toLowerCase();document.querySelectorAll('.item').forEach(el=>{{el.hidden=!el.textContent.toLowerCase().includes(q)}})}});</script></body></html>"""
