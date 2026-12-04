"""A deterministic, explicitly synthetic tour; no repository or Git required."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from rich.console import Console


def demo_report() -> dict[str, Any]:
    """Return sample evidence in the same schema used by real PR reviews."""
    size = {
        "id": "demo-large-file",
        "rule": "large-file",
        "path": "billing/service.py",
        "line": 1,
        "severity": "warning",
        "status": "new",
        "message": "635 lines exceeds the configured 500-line review threshold",
        "evidence": {"lines": 635, "threshold": 500},
    }
    missed = {
        "id": "demo-uncovered-lines",
        "rule": "uncovered-added-lines",
        "path": "billing/service.py",
        "line": 453,
        "severity": "warning",
        "status": "new",
        "message": "12 added executable lines have zero hits in the supplied report",
        "evidence": {"uncovered_lines": list(range(453, 465))},
    }
    return {
        "schema_version": 2,
        "kind": "review",
        "demo": True,
        "target_commit": "1" * 40,
        "base_commit": "1" * 40,
        "head_commit": "2" * 40,
        "history": {"commits_analyzed": 40, "limit": 200, "revision": "1" * 40},
        "packages": [],
        "package_summary": [],
        "model": {"fitted": False},
        "changed_source_files": 2,
        "checklist": [
            {
                "path": "billing/service.py",
                "line": 453,
                "lines": 635,
                "risk": 0.81,
                "rank": 1,
                "calibration": "global",
                "evidence": [
                    {
                        "kind": "defect_history",
                        "weight": 0.34,
                        "text": "7 bug fixes traced to this file in 12 months",
                        "refs": ["a1b2c3d"],
                    },
                    {
                        "kind": "missing_cochange",
                        "weight": 0.21,
                        "text": "billing/models.py changed with this file in 6 commits; not in this diff",
                        "refs": ["billing/models.py"],
                    },
                ],
                "mitigating": [],
                "context": {"ai_authored_lines": 112, "owners": ["@alice"]},
                "recent_commits": 12,
                "related_files": [{"path": "billing/models.py", "cochanges": 6}],
                "findings": [size, missed],
                "coverage": {
                    "covered": 171,
                    "uncovered": list(range(453, 465)),
                    "unmapped_added_lines": 0,
                },
                "priority": 218,
            },
            {
                "path": "auth/session.py",
                "line": 24,
                "lines": 148,
                "risk": 0.12,
                "rank": 2,
                "calibration": "global",
                "evidence": [],
                "mitigating": [],
                "context": {},
                "recent_commits": 3,
                "related_files": [],
                "findings": [],
                "coverage": None,
                "priority": 4,
            },
        ],
        "history_hotspots": [
            {
                "path": "billing/service.py",
                "lines": 635,
                "recent_commits": 12,
                "activity_weight": 7620,
            },
            {
                "path": "billing/models.py",
                "lines": 210,
                "recent_commits": 6,
                "activity_weight": 1260,
            },
        ],
        "findings": [size, missed],
        "new_warnings": 2,
        "coverage": {
            "available": True,
            "commit": "2" * 40,
            "covered": 171,
            "uncovered": 12,
            "unmapped_added_lines": 0,
            "percent": 93.4,
        },
        "warnings": [
            "Demo: all paths, commits, history and coverage are synthetic. No repository was scanned and no tests were executed."
        ],
        "notes": [
            "File size and churn are review heuristics, not defect predictions.",
            "Coverage percentages apply only to mapped added executable lines in a supplied report.",
            "Begin with advisory reports; enable blocking gates only after choosing your policy.",
        ],
    }


def render_demo(console: "Console", report: dict[str, Any]) -> None:
    """A compact first-run tour with an ASCII fallback for redirected/legacy consoles."""
    from rich import box
    from rich.panel import Panel
    from rich.table import Table

    try:
        "─·—".encode(console.encoding)
        unicode_ok = True
    except (UnicodeEncodeError, LookupError):
        unicode_ok = False
    separator = " · " if unicode_ok else " | "
    console.print(
        Panel(
            "[bold cyan]devscope demo[/bold cyan]\n"
            + separator.join(["Synthetic sample", "no repository scanned", "no tests executed"]),
            border_style="cyan",
            box=box.ROUNDED if unicode_ok else box.ASCII,
            expand=False,
        )
    )
    console.print(
        "[bold]Review the right files first"
        + ("—" if unicode_ok else " - ")
        + "with evidence.[/bold]\n"
    )
    table = Table(show_header=True, expand=True, box=box.HEAVY_HEAD if unicode_ok else box.ASCII)
    table.add_column("Review first", style="cyan", ratio=2)
    table.add_column("Evidence", ratio=3)
    first, second = report["checklist"]
    table.add_row(
        first["path"],
        f"{first['lines']} lines{separator}touched in {first['recent_commits']} target-history commits",
    )
    table.add_row(
        "  New warnings",
        f"Large file; {report['coverage']['uncovered']} added executable lines have zero hits",
    )
    related = first["related_files"][0]
    table.add_row(
        "  Check interactions",
        f"{related['path']}{separator}{related['cochanges']} observed co-changes",
    )
    table.add_row(second["path"], f"Risk {second['risk']:.2f}")
    console.print(table)
    console.print(
        f"\n[bold]Sample patch coverage:[/bold] {report['coverage']['percent']}% of mapped added executable lines"
    )
    console.print(
        "[dim]Heuristic review leads; supplied coverage is distinct from test-file counts.[/dim]"
    )
    console.print(
        "\n[bold]Try your repository[/bold]\n  devscope onboard .\n  devscope review . --base origin/main"
    )
    console.print(
        "\n[bold]Export this sample[/bold]\n  devscope demo --format html --output demo.html"
    )
