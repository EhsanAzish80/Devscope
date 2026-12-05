"""Pre-index approved corpus clones while the replay harness is developed."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from devscope.bench.corpus import load_corpus, validate_corpus
from devscope.index.incremental import RepositoryIndexer


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--clone-root", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--hydrate", action="store_true")
    parser.add_argument("--repo", action="append", dest="repos")
    args = parser.parse_args()
    corpus = load_corpus()
    errors = validate_corpus(corpus)
    if errors or corpus["status"] != "approved":
        raise SystemExit("Corpus is not approved: " + "; ".join(errors))
    repositories = [
        repo
        for repo in corpus["repositories"]
        if not args.repos or str(repo["repo"]) in set(args.repos)
    ]
    if args.repos and len(repositories) != len(set(args.repos)):
        raise SystemExit("One or more --repo values are not in the approved corpus")
    if args.hydrate:
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(lambda repo: hydrate(args.clone_root, repo), repositories))
    os.environ["DEVSCOPE_CACHE_DIR"] = str(args.cache_dir)
    for number, repo in enumerate(repositories, start=1):
        name = str(repo["repo"])
        clone = args.clone_root / name.replace("/", "__")
        result = RepositoryIndexer(clone, ref=str(repo["sha"])).build()
        print(
            json.dumps(
                {
                    "position": number,
                    "total": len(repositories),
                    "repo": name,
                    "commits": result.total_commits,
                    "bug_intro": result.bug_intro_rows,
                    "rebuilt": result.rebuilt,
                }
            ),
            flush=True,
        )


def hydrate(clone_root: Path, repo: dict[str, Any]) -> None:
    """Materialize promised objects for one pinned audit clone."""
    name = str(repo["repo"])
    clone = clone_root / name.replace("/", "__")
    subprocess.run(
        ["git", "fetch", "--refetch", "--no-filter", "origin", str(repo["sha"])],
        cwd=clone,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    print(json.dumps({"hydrated": name}), flush=True)


if __name__ == "__main__":
    main()
