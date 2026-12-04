"""The first-run tour works without Git or touching a user's checkout."""

import json
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from devscope.cli import cli
from devscope.demo import demo_report
from devscope.reports import report_html, report_markdown


def test_demo_needs_no_repository_git_or_files(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    with patch("subprocess.run", side_effect=AssertionError("Demo may not invoke commands")):
        result = CliRunner().invoke(cli, ["demo"])
    assert result.exit_code == 0, result.output
    assert "Synthetic sample" in result.output
    assert "billing/service.py" in result.output
    assert "devscope onboard ." in result.output
    assert list(tmp_path.iterdir()) == []


def test_demo_formats_are_consistent_and_explicitly_labelled(tmp_path: Path) -> None:
    runner = CliRunner()
    output = runner.invoke(cli, ["demo", "--format", "json"])
    data = json.loads(output.output)
    assert data["demo"] is True
    assert data["new_warnings"] == 2
    assert sum(item["status"] == "new" for item in data["findings"]) == 2
    assert "synthetic" in " ".join(data["warnings"])
    assert "Demo — synthetic data" in report_markdown(data)
    assert "DEVSCOPE / SYNTHETIC DEMO" in report_html(data)
    html = tmp_path / "demo.html"
    result = runner.invoke(cli, ["demo", "--format", "html", "--output", str(html)])
    assert result.exit_code == 0, result.output
    assert "synthetic sample" in result.output
    assert "Demo · PR review" in html.read_text()
    assert "93.4%" in html.read_text()
    assert "https://" not in html.read_text()


def test_demo_returns_fresh_data_each_time() -> None:
    first = demo_report()
    first["checklist"][0]["findings"].clear()
    assert len(demo_report()["checklist"][0]["findings"]) == 2


def test_demo_supports_ascii_only_consoles() -> None:
    import io

    from rich.console import Console

    from devscope.demo import render_demo

    class ASCIIStream(io.StringIO):
        @property
        def encoding(self) -> str:
            return "ascii"

        def write(self, value: str) -> int:
            value.encode("ascii")
            return super().write(value)

    stream = ASCIIStream()
    render_demo(Console(file=stream, width=80), demo_report())
    assert "billing/service.py" in stream.getvalue()
    assert "Synthetic sample" in stream.getvalue()
