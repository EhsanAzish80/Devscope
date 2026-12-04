# Screenshot and sample provenance

- `terminal-demo.svg` is exported from the actual `devscope demo` CLI through Rich's SVG renderer. `terminal-demo.jpg` is a browser screenshot of that exported output.
- `html-report.jpg` is a browser screenshot of `devscope demo --format html` output. Every path, commit, history count and coverage value in the demo is explicitly synthetic.
- `pr-comment.jpg` is a screenshot of the actual bot report on [Action PR #3](https://github.com/EhsanAzish80/devscope-action/pull/3#issuecomment-7410424486). It reports real repository metadata; it is not a fabricated GitHub interface.
- `demo.html`, `demo.md` and `demo.json` use the shared production report formatters.

Regenerate sample data and the terminal SVG with `uv run python scripts/render-demo.py`.
Capture screenshots from the resulting pages; do not edit numbers or fabricate UI.
