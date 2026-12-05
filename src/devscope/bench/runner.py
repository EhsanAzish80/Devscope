"""Resumable orchestration for corpus replay, fitting and reporting."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from devscope.bench.corpus import load_corpus, validate_corpus
from devscope.bench.fit import fit_global, write_weights
from devscope.bench.p3b import (
    P3B_SCHEMA_VERSION,
    CochangeResult,
    evaluate_p3b,
    replay_repository_p3b,
    summarize_p3b,
    write_p3b_artifacts,
)
from devscope.bench.replay import (
    REPLAY_SCHEMA_VERSION,
    ReplayRow,
    read_rows,
    replay_repository,
    write_rows,
)
from devscope.bench.report import evaluate, summary, write_artifacts
from devscope.index.git_reader import GitReader
from devscope.index.store import cache_path


def run_corpus(
    clone_root: Path,
    cache_directory: Path,
    output_directory: Path,
    weights_path: Path,
) -> dict[str, Any]:
    """Replay the approved corpus, resume shards, fit training repos, then score all repos."""
    corpus = load_corpus()
    errors = validate_corpus(corpus)
    if errors or corpus["status"] != "approved":
        raise ValueError("Corpus is not approved: " + "; ".join(errors))
    os.environ["DEVSCOPE_CACHE_DIR"] = str(cache_directory)
    holdout = set(corpus["holdout"]["repositories"])
    all_rows = []
    shards = output_directory / "shards"
    for position, item in enumerate(corpus["repositories"], start=1):
        name = str(item["repo"])
        shard = shards / f"{name.replace('/', '__')}.jsonl"
        if shard.exists():
            metadata, rows = read_rows(shard)
            if (
                metadata.get("sha") == item["sha"]
                and metadata.get("schema_version") == REPLAY_SCHEMA_VERSION
            ):
                all_rows.extend(rows)
                print(json.dumps({"repo": name, "position": position, "resumed": True}), flush=True)
                continue
        clone = clone_root / name.replace("/", "__")
        index_path = cache_path(GitReader(clone).common_dir)
        rows = replay_repository(name, clone, str(item["sha"]), index_path, holdout=name in holdout)
        write_rows(
            shard,
            rows,
            {
                "repo": name,
                "sha": item["sha"],
                "schema_version": REPLAY_SCHEMA_VERSION,
            },
        )
        all_rows.extend(rows)
        print(json.dumps({"repo": name, "position": position, "rows": len(rows)}), flush=True)
    training_shas = {
        str(item["repo"]): str(item["sha"])
        for item in corpus["repositories"]
        if item["repo"] not in holdout
    }
    weights = fit_global(all_rows, training_shas)
    write_weights(weights_path, weights)
    results = evaluate(all_rows, weights)
    report = summary(results, holdout)
    write_artifacts(output_directory, results, report)
    return report


def run_p3b(
    clone_root: Path,
    cache_directory: Path,
    output_directory: Path,
    weights_path: Path,
) -> dict[str, Any]:
    """Run the frozen final retest with resumable repository shards."""
    corpus = load_corpus()
    errors = validate_corpus(corpus)
    if errors or corpus["status"] != "approved":
        raise ValueError("Corpus is not approved: " + "; ".join(errors))
    os.environ["DEVSCOPE_CACHE_DIR"] = str(cache_directory)
    holdout = set(corpus["holdout"]["repositories"])
    weights = json.loads(weights_path.read_text(encoding="utf-8"))
    if weights.get("fitted") is not True:
        raise ValueError("P3b requires the frozen fitted v2 weights")
    all_rows = []
    all_cochanges: list[CochangeResult] = []
    counts: dict[str, dict[str, int]] = {}
    shards = output_directory / "p3b-shards"
    for position, item in enumerate(corpus["repositories"], start=1):
        name = str(item["repo"])
        shard = shards / f"{name.replace('/', '__')}.json"
        payload: dict[str, Any] | None = None
        if shard.exists():
            candidate = json.loads(shard.read_text(encoding="utf-8"))
            metadata = candidate.get("metadata", {})
            if (
                metadata.get("sha") == item["sha"]
                and metadata.get("schema_version") == P3B_SCHEMA_VERSION
            ):
                payload = candidate
        if payload is None:
            clone = clone_root / name.replace("/", "__")
            index_path = cache_path(GitReader(clone).common_dir)
            rows, cochanges, eligible = replay_repository_p3b(
                name, clone, str(item["sha"]), index_path
            )
            payload = {
                "metadata": {
                    "repo": name,
                    "sha": item["sha"],
                    "schema_version": P3B_SCHEMA_VERSION,
                    "eligible": eligible,
                },
                "rows": [row.__dict__ for row in rows],
                "cochanges": [row.__dict__ for row in cochanges],
            }
            shard.parent.mkdir(parents=True, exist_ok=True)
            temporary = shard.with_suffix(".tmp")
            temporary.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
            temporary.replace(shard)
        rows = [ReplayRow(**row) for row in payload["rows"]]
        cochanges = [CochangeResult(**row) for row in payload["cochanges"]]
        all_rows.extend(rows)
        all_cochanges.extend(cochanges)
        sampled = len({row.unit for row in rows})
        counts[name] = {
            "eligible": int(payload["metadata"]["eligible"]),
            "sampled": sampled,
            "holdout": int(name in holdout),
        }
        print(
            json.dumps(
                {
                    "repo": name,
                    "position": position,
                    "eligible": counts[name]["eligible"],
                    "sampled": sampled,
                }
            ),
            flush=True,
        )
    results = evaluate_p3b(all_rows, weights)
    report = summarize_p3b(results, all_cochanges, holdout, counts)
    write_p3b_artifacts(output_directory, results, all_cochanges, report)
    return report
