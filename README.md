# Devscope

A quick, local review of an unfamiliar codebase. Devscope shows repository size, languages, test-file presence, and code files worth inspecting first. It can also produce JSON for automation and a heuristic grade for a CI gate.

[![CI](https://github.com/EhsanAzish80/Devscope/actions/workflows/ci.yml/badge.svg)](https://github.com/EhsanAzish80/Devscope/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/devscope.svg)](https://pypi.org/project/devscope/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

## Try it

Requires Python 3.9 or newer and Git for repository history signals.

```bash
pipx install devscope
devscope scan /path/to/repository
```

From this checkout:

```bash
uv sync --all-extras
uv run devscope scan .
```

Nothing is uploaded. Devscope reads files in the selected directory and keeps its scan cache there as `.devscope_cache` (use `--no-cache` to avoid writing it).

## What the report tells you

- **Files to review:** source files flagged by size, directory depth, and whether tests are nearby. These are inspection leads, not confirmed defects.
- **Test-file ratio:** number of detected test files divided by source files. It is **not** executed-line coverage or a claim that tests pass.
- **Heuristic grade:** a weighted summary of file size, directory depth, test-file ratio, Git activity, and hotspots. The component scores are shown in `devscope scan` and in JSON. It is not a measured code-quality standard.
- **Risk and onboarding labels:** coarse classifications from the same signals. Read the underlying data before using a label to make a decision.

Devscope works best as a first pass on a repository you have not seen before. Use your language's test runner, coverage tool, and code review for stronger evidence.

## Commands

```bash
devscope scan .                 # Terminal report and findings
devscope summary .              # Markdown report
devscope summary . --compact    # One-line report
devscope summary . --json       # Machine-readable summary
devscope ci . --fail-under B    # Exit 2 if the grade is below B
```

`ci` exits 0 when thresholds pass, 2 when a threshold fails, and 1 on an analysis error. `scan --json` returns the full analysis, while `summary --json` returns a smaller object with `health`, `test_ratio`, `review_areas`, and other summary fields. They are different schemas; see `tests/test_json_output.py` and `tests/test_summary.py` for examples.

A grade can move because history or test-file counts changed, even if a PR's code did not. Set CI thresholds with that in mind.

## GitHub Action

The [Devscope Action](https://github.com/EhsanAzish80/devscope-action) runs the published PyPI package. Its fixes and the CLI's changes must both be released before a workflow using `@v1` receives this upgrade.

```yaml
name: Codebase review
on: [pull_request, push]
permissions:
  contents: read
  pull-requests: write
jobs:
  devscope:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: EhsanAzish80/devscope-action@v1
        with:
          fail-under: B
```

On forked PRs, GitHub may give the workflow a read-only token. In that case the Action still reports results and runs the gate, but cannot post a PR comment. Do not use `pull_request_target` to run untrusted checkout code with a write token.

## Development

```bash
uv sync --all-extras
uv run pytest
uv run ruff check src/devscope tests
uv run mypy src/devscope
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for code style and test guidance. Bug reports and examples of confusing scores are welcome in [Issues](https://github.com/EhsanAzish80/Devscope/issues).

MIT licensed. See [LICENSE](LICENSE).

### Compare a pull request with its base

The comparison command is available in the merged source and is not yet in the
published PyPI package. From your repository root, install the verified CLI commit
in a virtual environment (macOS/Linux):

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'git+https://github.com/EhsanAzish80/Devscope.git@d9849fddd644f98a67985115af74c74ff0a5230e'
devscope scan .
git fetch origin main
devscope compare . --base origin/main
# A report suitable for a PR comment or CI summary:
devscope compare . --base origin/main --format markdown
# Structured before/after values:
devscope compare . --base origin/main --format json
```

The comparison uses `merge-base(target, head)` → head (`HEAD` by default;
use `--head <ref>` to override). An advancing target branch does not appear as
PR changes. Dirty and untracked files are excluded; commit changes before comparing.
Positive deltas mean larger counts, not improvements. Review areas are file-size
heuristics, and their disappearance does not establish that a defect was fixed.
Git activity is excluded from both snapshots; symlinks, submodules, and files
excluded by Git archive attributes are omitted. Full history and both refs must
be available. The command is advisory and does not impose regression gates.

Save this as `.github/workflows/devscope.yml`, or copy the complete
[example workflow](examples/pr-comparison.yml). It compares the PR's exact head
commit with its merge base and requires no write permissions:

```yaml
name: PR comparison
on: pull_request
permissions:
  contents: read
jobs:
  compare:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
          ref: ${{ github.event.pull_request.head.sha }}
      - uses: actions/setup-python@v5
        with:
          python-version: '3.12'
      # Merged, compare-capable CLI commit; no unreleased PyPI version required.
      - run: python -m pip install 'git+https://github.com/EhsanAzish80/Devscope.git@d9849fddd644f98a67985115af74c74ff0a5230e'
      - name: Compare committed snapshots
        env:
          BASE_SHA: ${{ github.event.pull_request.base.sha }}
          HEAD_SHA: ${{ github.event.pull_request.head.sha }}
        run: devscope compare . --base "$BASE_SHA" --head "$HEAD_SHA" --format markdown >> "$GITHUB_STEP_SUMMARY"
```

This adds a job summary without posting comments or granting write permissions.

The GitHub Action can also update one PR comment with the comparison. See the
[Action's comparison setup](https://github.com/EhsanAzish80/devscope-action#pr-comparison)
for its pinned installation, required history, and optional comment permission.
