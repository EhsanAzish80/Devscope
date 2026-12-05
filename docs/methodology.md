# Devscope P3 backtest

Held-out median Lift@3: **1.36** (95% bootstrap CI 0.00-3.41).

Relative to size-only median Recall@3: **-3.3%**. Product gate: **FAIL**.

Eligible held-out repositories: **6**.

The headline is computed only on repositories excluded entirely from fitting. Features use strict `landed_at < as_of`; labels may use fixes landing within the following 12 months. Raw merge-level results are in `per-merge.csv`.

## Interpretation

The holdout estimate is underpowered. Only 6 of 10 held-out repositories produced an
eligible unit, and one repository contributed almost all held-out units. It is not valid
evidence for either success or failure on its own.

The paired all-corpus comparison is more informative. Across the same 709 eligible units,
v2 beat size-only on 53, tied on 586, and lost on 70. Mean Recall@3 was 0.695 for v2 and
0.706 for size-only; mean effort-aware Popt was 0.531 and 0.520 respectively. This run
therefore found no measurable history advantage over ranking by changed lines.

Recall@3 also counts bug lines, which structurally favors large files and diffs. The result
does not establish that history has no signal; it establishes that this protocol cannot
separate that signal from size strongly enough to support the product claim.

## Pre-registered final retest (P3b)

This protocol was fixed before inspecting any P3b result. There will be no second retest.

- Replay the 24 months after the training cutoff rather than 6 months.
- Sample at most 40 eligible units per repository with a deterministic seed recorded in
  the output. Sampling is uniform within each repository and occurs before scoring.
- Label each changed file as binary: whether a later fix landing within 12 months blames
  that file. Bug-line counts are not used by the primary metric.
- Primary metric: file-level Recall@3, evaluated on paired rankings for the exact same
  units.
- Primary comparison: Devscope v2 minus size-only, summarized with a paired,
  repository-stratified bootstrap. Repositories, then units within repositories, are
  resampled with replacement.
- Gate: the bootstrap 95% confidence interval for the paired Recall@3 difference must
  exclude zero on the positive side. If it does not, risk ranking is dropped permanently.
- Report eligible and sampled units per repository, all paired win/tie/loss counts, Popt,
  the fixed random seed, and the raw per-unit CSV. No corpus, feature, label, sampling, or
  gate change is allowed after the run starts.

## Co-change utility test

This is a separate measurement of the MCP behavior, not a substitute for the P3b gate.
For commits that change a file with a high-confidence partner (confidence at least 0.5,
support at least 3), compare omitted-partner commits with commits that include the partner.
Measure whether a fix touching the partner lands within 30 days. Report both rates, their
paired repository-level difference, a repository-stratified bootstrap interval, and the
full eligible counts. This result may be used as a product headline only if the interval
excludes zero on the positive side.

## P3b result

The final retest was run on December 5, 2026 with sampling seed `20261204`.
The primary result is reported first, as preregistered:

- **Held-out file-level Recall@3, v2 minus size-only: +0.0032**
  (95% repository-stratified paired bootstrap CI **-0.0370 to +0.0512**).
- **Gate: FAIL.** The interval includes zero, so Devscope will not ship or make claims
  about predictive risk ranking.
- Seven held-out repositories produced eligible units. next.js had 811 eligible units
  but contributed only the capped sample of 40.
- Across all 1,060 paired units, v2 won 50, tied 936 and lost 74. Mean Popt was 0.451
  for v2 and 0.439 for size-only.

The separate co-change utility result also did not support the proposed headline:

- Partner omitted: **25.57%** had a fix touching the partner within 30 days
  (4,016 of 15,704 events).
- Partner included: **31.83%** (6,810 of 21,395 events).
- Omitted/included rate ratio: **0.80** (95% repository-stratified bootstrap CI
  **0.65 to 0.97**).
- Paired repository-level rate difference: **-4.51 percentage points**
  (95% CI **-6.78 to -2.36**).

The initial run used `626f63f`. It revealed a reporting bug: the co-change point ratio
averaged repository ratios and contradicted the displayed pooled rates. The estimator was
corrected alone in `62967cf`; the full run was then restarted from empty shards. The raw
rankings and partner-event rows from both runs were identical. The committed artifacts in
`docs/bench/` are from the corrected run. There will be no further retest.

Devscope 0.4.0 is therefore positioned around local, point-in-time repository facts and
agent workflow integration, not a validated risk score or predictive co-change claim.
