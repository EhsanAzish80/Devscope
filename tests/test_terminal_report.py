"""Render the report at actual terminal widths."""

import io
from pathlib import Path

from click.testing import CliRunner
from rich.console import Console

from devscope.cli import cli


def test_report_widths(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "app.py").write_text("print('hello')\n")
    for width in (60, 120):
        output = io.StringIO()
        monkeypatch.setattr(
            "devscope.cli.console", Console(file=output, width=width, color_system=None)
        )
        result = CliRunner().invoke(cli, ["scan", str(tmp_path), "--no-cache"])
        assert result.exit_code == 0, result.output
        rendered = output.getvalue()
        assert "Analysis complete" in rendered
        assert "Test Files" in rendered
        assert "Dependencies" in rendered
        assert "\\n" not in rendered
        assert max(map(len, rendered.splitlines())) <= width
