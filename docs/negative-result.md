# We tried to beat “review the biggest file first.” We couldn't.

Devscope began with a plausible idea: repository history might identify the files
in a pull request that deserve attention better than diff size alone. Files with
recent fixes, heavy churn, unfamiliar authorship or missing co-change partners seem
like they should be riskier.

We built the history index, point-in-time feature layer and replay harness needed to
test that idea without reading the future. Then we preregistered one final retest so
we could not keep changing the experiment until it passed.

## The test

The final P3b run replayed 24 months of first-parent history across a pinned corpus.
It labelled a changed file when a later fix, landing within 12 months, blamed that
file. Each repository contributed at most 40 sampled units, preventing next.js from
dominating the result. Ten repositories were held out entirely from model fitting.

The primary comparison was paired: Devscope v2 and size-only ranked the exact same
files in the exact same units. The gate required the 95% repository-stratified
bootstrap interval for v2 minus size-only Recall@3 to be wholly above zero.

## What happened

The gate failed.

- Across 165 held-out units in seven repositories, the preregistered repo-balanced
  difference was **+0.0032**, with a 95% CI of **-0.0370 to +0.0512**.
- Across all 1,060 paired units in 44 repositories, v2 won 50, tied 936 and lost 74.
- Mean Recall@3 was about **0.668 for v2** and **0.679 for size-only**.
- next.js had 811 eligible units but contributed only 40, so the cap did its job.

We also tested the behavior behind the co-change suggestion. When a commit omitted
a high-confidence partner, a fix touched that partner within 30 days in **25.6%** of
cases. When the commit included the partner, the rate was **31.8%**. The omitted to
included ratio was **0.80** (95% CI **0.65 to 0.97**). Larger, more active changes
probably confound this comparison, but that same confounding rules out a causal
claim that omitting the partner creates bugs.

## What we changed

We accepted the result. Devscope 0.4.0 removes predictive ranking and the `file_risk`
tool. Co-change is presented only as a historical fact: two files often changed
together, so an agent may check whether that context is relevant. The Stop hook is
opt-in, advisory and fail-open.

The useful part remains: a local, open-source MCP server that gives coding agents
traced fix history, recent ownership, co-change facts and import blast radius without
running repository code or sending source to a service.

That is a smaller claim than the one we started with. It is also the one the evidence
supports.

## Reproduce it

The frozen protocol, both runner commits, confidence intervals and interpretation are
in [methodology.md](methodology.md). The paired unit data and summary are in
[`docs/bench/`](bench/). The initial reporting run used `626f63f`; a co-change ratio
aggregation bug was corrected alone in `62967cf`, after which the full replay was
restarted from empty shards. The raw rankings and partner events were identical.
