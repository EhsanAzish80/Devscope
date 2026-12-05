"""Resumable orchestration for corpus replay, fitting and reporting."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from devscope.bench.corpus import load_corpus, validate_corpus
from devscope.bench.fit import fit_global, write_weights
from devscope.bench.replay import (
    REPLAY_SCHEMA_VERSION,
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
