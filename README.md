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

The [Devscope Action](https://github.com/EhsanAzish80/devscope-action) 1.2.0 is released and available through `@v1`. Set `devscope-version: '0.2.0'` for the current published comparison engine.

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
          devscope-version: '0.2.0'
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

The comparison command is published in 0.2.0. From your repository root, install it
in a virtual environment (macOS/Linux):

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'devscope==0.2.0'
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
Git activity is excluded from both snapshots; symlinks and submodules are omitted.
Published 0.2.0 also omits archive export-ignored files. The 0.3.0 source reads
tracked regular files directly, including files marked export-ignore. Full history and both refs must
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
      # Pin the published comparison engine.
      - run: python -m pip install 'devscope==0.2.0'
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

## Review guidance (0.3.0 development)

The following commands are available in this checkout. They are not in the
published 0.2.0 package yet. Install this checkout with `uv sync --all-extras`
and prefix commands with `uv run`, or install a reviewed feature commit.

```bash
# Focus on changed source files; source links point to the exact head commit.
devscope review . --base origin/main --repo-url https://github.com/owner/repo
# Optional gate: existing or accepted warnings do not fail CI.
devscope review . --base origin/main --fail-on-new --format json
# Standalone, filterable HTML with no external assets or network calls.
devscope review . --base origin/main --format html --output review.html
# Repo-wide history-aware hotspots without a PR diff:
devscope review . --base HEAD --format markdown
# Onboarding: modules, candidate entry points, manifests, tests and declared commands.
devscope onboard .
devscope onboard . --format html --output onboarding.html
```

Reviews compare committed snapshots from the merge base to the head. Dirty files
are excluded. Scans and onboarding maps inspect the working tree. Neither review
nor onboarding executes repository commands or source files.

### Review checklist and history

The checklist ranks changed source files using configured warnings, file size,
and observed change frequency. Each item contains concrete evidence and optional
links to source. A separate hotspot list ranks files by lines × observed commits.
History uses up to 200 non-merge target-branch commits by default; these counts
are not a time-based churn rate. Co-change suggestions require at least two
observations and ignore commits touching more than 30 files. They suggest
interactions to inspect, not proven dependencies or defects.

### Configuration and monorepos

Commit `.devscope.json` at the repository root:

```json
{
  "exclude": ["**/generated/**", "**/vendor/**"],
  "packages": ["packages/api", "packages/web"],
  "large_file_lines": 500,
  "history_limit": 200,
  "checklist_limit": 10
}
```

All fields are optional. An empty `packages` list selects the whole repository.
Exclusions use gitignore-style patterns. `scan`, `ci`, `summary`, baseline creation
and onboarding respect the working-tree configuration. Reviews use the target
commit's configuration for **both** snapshots; a PR cannot weaken its own gate.
Reviews include tracked code even if a PR changes `.gitignore` or marks files
`export-ignore`; use target-branch `exclude` settings for intentional exclusions.
You can explicitly override it locally with `--config path.json`.

Use `devscope review . --base origin/main --package packages/api` to select one
package; repeat `--package` for several. Selected packages must be within configured
scopes. Review from the repository root so Git history and coverage paths have a
single coordinate system. Package summaries retain per-package counts.

### Baselines and new-issue gates

```bash
devscope baseline . --output .devscope-baseline.json
# Inspect and commit the baseline to the target branch before enabling a gate.
devscope review . --base origin/main --fail-on-new
```

The initial configurable warning is `large-file`, for non-test source files above
`large_file_lines`. Supplying coverage adds measured `uncovered-added-lines`
warnings. The gate exits 2 only for new warnings, 0 otherwise, and 1 on errors.
A full JSON/HTML report is written before an exit-2 result.

Unchanged rule/path identities present at the merge base are `existing`; IDs in
the target's `.devscope-baseline.json` are `accepted`. Baselines preserve explicit
acceptance across branches, and can be regenerated for review. Renames are
remove/add; findings for a renamed file get new IDs. The default baseline also
comes from the target commit, so a PR cannot accept its own findings. An explicit
`--baseline` is a local override and should not point to PR-controlled policy in CI.
This gate is opt-in because file-size thresholds remain heuristics.

### Import measured coverage

Generate coverage for the exact PR head with your test runner first. Devscope
reads LCOV (`.info`) and Cobertura XML; it does not execute tests or generate
coverage itself.

```bash
devscope review . --base origin/main --head HEAD \
  --coverage coverage.info --coverage-commit HEAD --fail-on-new
```

`--coverage-commit` is required and must resolve to the reviewed head. It is a
caller-supplied provenance assertion, not independent proof that the report is
fresh. For reports with absolute source paths from another machine, set
`--coverage-root /original/repository/root`. Cobertura `<sources>` paths are
resolved relative to that root; ambiguous roots are rejected.

Patch coverage uses only added/modified lines that appear as executable lines in
the supplied report. Zero-hit mapped lines are uncovered. Lines absent from the
report are `unmapped_added_lines` (which may include comments or blank lines),
not assumed covered or uncovered. No matched executable lines produces unknown
coverage, never 100%. XML DTDs/entities are rejected. Reports are limited to 64 MiB.

### Offline reports and onboarding maps

HTML exports include a search filter, evidence, findings, revision provenance and
complete JSON data. They contain no analytics, remote fonts, remote scripts or
source-code uploads. Optional source links open GitHub when clicked. Repository
text is escaped before rendering. Review the report before sharing its paths and
metadata outside your team.

Onboarding maps show configured packages, module file counts, conventional
entry-point candidates, dependency manifests, test files, documentation and
commands/entry points declared in `package.json` or `pyproject.toml`. Commands are
displayed verbatim as data and **never executed**. Filename-based entry points
are candidates; Devscope does not claim to reconstruct an execution graph.
