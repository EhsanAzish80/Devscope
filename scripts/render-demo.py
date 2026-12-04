"""Rebuild documentation demo assets from the CLI and shared report renderers."""

import io
import json
from pathlib import Path

from click.testing import CliRunner
from rich.console import Console

import devscope.cli as cli_module
from devscope.demo import demo_report
from devscope.reports import report_html, report_markdown

assets = Path(__file__).resolve().parents[1] / "docs/assets"
assets.mkdir(parents=True, exist_ok=True)
console = Console(file=io.StringIO(), width=100, record=True, force_terminal=True)
previous = cli_module.console
try:
    cli_module.console = console
    result = CliRunner().invoke(cli_module.cli, ["demo"])
finally:
    cli_module.console = previous
if result.exit_code:
    raise SystemExit(result.output)
console.save_svg(str(assets / "terminal-demo.svg"), title="devscope demo · synthetic sample")
report = demo_report()
(assets / "demo.html").write_text(report_html(report), encoding="utf-8")
(assets / "demo.md").write_text(report_markdown(report) + "\n", encoding="utf-8")
(assets / "demo.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
print(f"Rendered demo assets in {assets}")
