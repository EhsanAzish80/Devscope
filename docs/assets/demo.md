> **Demo — synthetic data.** No repository was scanned and no tests were executed.

## Devscope review checklist

Merge base `1111111111111111111111111111111111111111` → head `2222222222222222222222222222222222222222`

**2 new warnings** · 2 changed source files · 40 target-history commits analyzed

### 1. ` billing/service.py `

635 lines · touched in 12 analyzed target-history commits

- **new / large-file**: 635 lines exceeds the configured 500-line review threshold
- **new / uncovered-added-lines**: 12 added executable lines have zero hits in the supplied report
- Check interactions with ` billing/models.py ` (6 observed co-changes).

### 2. ` auth/session.py `

148 lines · touched in 3 analyzed target-history commits

- Inspect the changed behavior and its tests; no configured warning was triggered.

### Supplied patch coverage

93.4% of mapped added executable lines covered; 12 zero-hit lines; 0 added lines absent from the report (may include non-executable lines).

### History-aware hotspots

Ranked by file lines × observed target-history commits (an attention heuristic).

- ` billing/service.py `: 635 lines × 12 commits
- ` billing/models.py `: 210 lines × 6 commits

### Package summary

Whole repository selected.

### All configured findings

- **new** ` billing/service.py `: 635 lines exceeds the configured 500-line review threshold
- **new** ` billing/service.py `: 12 added executable lines have zero hits in the supplied report

### Interpretation

- File size and churn are review heuristics, not defect predictions.
- Coverage percentages apply only to mapped added executable lines in a supplied report.
- Begin with advisory reports; enable blocking gates only after choosing your policy.
- Demo: all paths, commits, history and coverage are synthetic. No repository was scanned and no tests were executed.
