# Changelog

## 0.4.1 — 2026-12-05

- Fixed the installed console entry point to preserve exit code 2 from
  `review --fail-on-new` and other explicit Click exits.

## 0.4.0 — 2026-12-05

- Added five local, read-only MCP tools for agent access to fix history, ownership,
  co-change facts, import blast radius and changed-file context.
- Added portable Claude Code, Cursor and Codex MCP configuration plus an opt-in,
  fail-open working-tree hook.
- Removed predictive risk ranking and the legacy `file_risk` MCP tool after the
  preregistered P3b evaluation found no improvement over ranking by file size.
- Published the complete negative result, paired per-unit data and methodology.
- Requires Python 3.11 or newer and tests Python 3.13 in CI.

## 0.3.0 — 2026-12-04

- Guided `devscope demo` with labelled synthetic data, no Git or repository required.
- Use-case quick starts, real screenshots and a downloadable offline sample.
- Changed-file review checklists with source links and bounded target-history evidence.
- History-aware hotspot ranking and co-change suggestions.
- Opt-in new-warning gates and target-branch baselines/configuration.
- LCOV/Cobertura import with exact-head assertion and explicit unknown coverage.
- Configurable exclusions, package scopes and monorepo summaries.
- Repository onboarding maps with declared commands displayed without execution.
- Searchable offline HTML exports and structured JSON.
- Corrected nonexistent setup-uv versions in health/benchmark workflows.
- Read tracked snapshots directly so PR ignore/archive attributes cannot hide review findings.

## 0.2.0 — 2026-12-04

- Actionable repository reports and clear heuristic/coverage wording.
- Committed merge-base comparisons in terminal, Markdown and JSON.
- Responsive terminal panels, corrected score-bar line breaks and grade colors.
- Verified pinned onboarding workflow and comparison regression tests.
