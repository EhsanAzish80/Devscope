# Commands

| Command | Purpose |
| --- | --- |
| `devscope demo` | Guided synthetic sample; no repository or Git required |
| `devscope onboard .` | Repository map and declared commands, without executing them |
| `devscope review . --base origin/main` | Evidence-led PR checklist and history hotspots |
| `devscope review . --base origin/main --fail-on-new` | Opt-in gate for new configured warnings (exit 2) |
| `devscope baseline .` | Write an acceptance baseline for review and commitment to the target branch |
| `devscope compare . --base origin/main` | Compact committed snapshot count comparison |
| `devscope scan .` | Repository inventory and heuristic health panels |
| `devscope summary . --json` | Machine-readable compact repository summary |
| `devscope ci . --fail-under B` | Absolute heuristic-grade gate |

`demo`, `review` and `onboard` support `--format terminal|markdown|json|html`.
Use `--output report.html` to save a report. `review` also supports source links,
coverage import, explicit baselines/configuration and repeatable `--package` scopes.
See `devscope COMMAND --help` and the [advanced guide](guide.md).

`review` exits 0 for successful advisory reporting, 2 for new warnings when
`--fail-on-new` is enabled, and 1 on errors. Reports are written before exit 2.
Absolute `ci` gates also use exit 2 for threshold failures.

`scan --json` and `summary --json` are different schemas. Review and demo share a
review schema, with `demo: true` explicitly marking synthetic data.
