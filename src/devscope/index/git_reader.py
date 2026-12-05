"""Small, offline-only Git subprocess adapter for the history index."""

import os
import subprocess
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


class GitError(RuntimeError):
    """Raised when a Git operation cannot be completed safely."""


@dataclass(frozen=True)
class CommitInfo:
    """Metadata needed by the indexer for one commit."""

    sha: str
    parents: tuple[str, ...]
    author_name: str
    author_email: str
    authored_at: int
    committed_at: int
    message: str


@dataclass(frozen=True)
class FileChange:
    """One numstat entry."""

    path: str
    old_path: Optional[str]
    additions: int
    deletions: int


class GitReader:
    """Read a local repository without hooks, network access, or GitPython."""

    def __init__(self, path: Path) -> None:
        self.root = Path(self.run(path, "rev-parse", "--show-toplevel").strip()).resolve()
        common = self.run(self.root, "rev-parse", "--path-format=absolute", "--git-common-dir")
        self.common_dir = Path(common.strip()).resolve()

    @staticmethod
    def run(cwd: Path, *args: str, input_text: Optional[str] = None) -> str:
        """Run Git with prompts, lazy fetching, hooks, and external diffs disabled."""
        env = os.environ.copy()
        env.update(
            {
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_NO_LAZY_FETCH": "1",
                "GIT_CONFIG_NOSYSTEM": "1",
            }
        )
        command = [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "diff.external=",
            "-c",
            "filter.lfs.smudge=",
            *args,
        ]
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            input=input_text,
            text=True,
            capture_output=True,
            check=False,
        )
        if completed.returncode != 0:
            detail = completed.stderr.strip() or "Git command failed"
            lowered = detail.lower()
            if "promisor remote" in lowered or "lazy fetch" in lowered:
                raise GitError(
                    "Repository is missing promised Git objects. Use a full clone or run "
                    "`git fetch --refetch` before indexing."
                )
            raise GitError(detail)
        return completed.stdout

    def head(self, ref: str = "HEAD") -> str:
        """Resolve a commit ref without assuming the working tree branch."""
        return self.run(self.root, "rev-parse", "--verify", f"{ref}^{{commit}}").strip()

    def is_ancestor(self, older: str, newer: str) -> bool:
        """Return whether older is reachable from newer."""
        try:
            self.run(self.root, "merge-base", "--is-ancestor", older, newer)
        except GitError:
            return False
        return True

    def revisions(self, *, since: Optional[str], max_count: int, ref: str = "HEAD") -> list[str]:
        """Return the selected history oldest first."""
        args = ["rev-list", "--topo-order", f"--max-count={max_count}"]
        if since:
            args.append(f"--since-as-filter={since}")
        args.append(ref)
        return list(reversed(self.run(self.root, *args).splitlines()))

    def commit_info(self, sha: str) -> CommitInfo:
        """Read commit metadata with record separators that are forbidden in refs."""
        payload = self.run(
            self.root,
            "show",
            "-s",
            "--no-show-signature",
            "--format=%H%x1f%P%x1f%aN%x1f%aE%x1f%at%x1f%ct%x1f%B%x1e",
            sha,
        )
        fields = payload.rstrip("\n\x1e").split("\x1f", 6)
        if len(fields) != 7:
            raise GitError(f"Could not parse commit {sha}")
        return CommitInfo(
            sha=fields[0],
            parents=tuple(fields[1].split()),
            author_name=fields[2],
            author_email=fields[3],
            authored_at=int(fields[4]),
            committed_at=int(fields[5]),
            message=fields[6].strip(),
        )

    def commit_infos(self, revisions: Sequence[str]) -> dict[str, CommitInfo]:
        """Read commit metadata in one subprocess for cold-index performance."""
        if not revisions:
            return {}
        payload = self.run(
            self.root,
            "log",
            "--no-walk=unsorted",
            "--stdin",
            "-z",
            "--no-show-signature",
            "--format=%H%x00%P%x00%aN%x00%aE%x00%at%x00%ct%x00%B",
            input_text="\n".join(revisions),
        )
        fields = payload.rstrip("\0").split("\0")
        if len(fields) % 7:
            raise GitError("Could not parse batched commit metadata")
        result: dict[str, CommitInfo] = {}
        for offset in range(0, len(fields), 7):
            sha, parents, name, email, authored_at, committed_at, message = fields[
                offset : offset + 7
            ]
            result[sha] = CommitInfo(
                sha=sha,
                parents=tuple(parents.split()),
                author_name=name,
                author_email=email,
                authored_at=int(authored_at),
                committed_at=int(committed_at),
                message=message.strip(),
            )
        return result

    def landed_at_pending(
        self, pending: Sequence[str], infos: dict[str, CommitInfo], ref: str = "HEAD"
    ) -> dict[str, int]:
        """Map only newly indexed commits to their first-parent landing timestamps."""
        selected = set(pending)
        if not selected:
            return {}
        first_parent_rows = self.run(
            self.root, "rev-list", "--first-parent", "--parents", ref
        ).splitlines()
        first_parent = [row.split()[0] for row in first_parent_rows]
        parents_by_sha: dict[str, tuple[str, ...]] = {}
        for row in first_parent_rows:
            parts = row.split()
            parents_by_sha[parts[0]] = tuple(parts[1:])
        mainline = set(first_parent)
        result = {
            sha: infos[sha].committed_at for sha in selected.intersection(mainline) if sha in infos
        }
        merges = [
            (sha, infos[sha].parents[0], infos[sha].committed_at)
            for sha in reversed(first_parent)
            if sha in infos and len(infos[sha].parents) > 1
        ]

        def merged_commits(item: tuple[str, str, int]) -> list[str]:
            merge_sha, first_parent_sha, _landed_at = item
            return self.run(self.root, "rev-list", f"^{first_parent_sha}", merge_sha).splitlines()

        if merges:
            workers = min(8, len(merges))
            with ThreadPoolExecutor(max_workers=workers) as executor:
                batches = list(executor.map(merged_commits, merges))
            for (_merge_sha, _first_parent_sha, landed_at), commits in zip(merges, batches):
                for sha in commits:
                    if sha in selected and sha not in mainline and sha not in result:
                        result[sha] = landed_at

        missing = selected.difference(result)
        if missing:
            new_merge_shas = {item[0] for item in merges}
            for merge_sha in reversed(first_parent):
                parents = parents_by_sha[merge_sha]
                if len(parents) <= 1 or merge_sha in new_merge_shas:
                    continue
                reachable = set(
                    self.run(self.root, "rev-list", f"^{parents[0]}", merge_sha).splitlines()
                )
                matched = missing.intersection(reachable)
                if not matched:
                    continue
                landed_at = self.commit_info(merge_sha).committed_at
                for sha in matched:
                    result[sha] = landed_at
                missing.difference_update(matched)
                if not missing:
                    break
        if missing:
            raise GitError(f"Could not determine landing time for {len(missing)} commits")
        return result

    def changes(self, sha: str) -> list[FileChange]:
        """Read rename-aware numstat entries for one commit."""
        raw = self.run(
            self.root,
            "diff-tree",
            "--root",
            "--no-commit-id",
            "-r",
            "-M",
            "--numstat",
            "-z",
            sha,
        )
        return self._parse_changes(raw)

    def changes_many(self, revisions: Sequence[str]) -> dict[str, list[FileChange]]:
        """Read rename-aware numstat for many commits in one Git process."""
        if not revisions:
            return {}
        payload = self.run(
            self.root,
            "log",
            "--no-walk=unsorted",
            "--stdin",
            "--root",
            "-M",
            "-z",
            "--format=%x1e%H",
            "--numstat",
            input_text="\n".join(revisions),
        )
        result: dict[str, list[FileChange]] = {}
        for record in payload.split("\x1e"):
            if not record:
                continue
            sha, separator, raw = record.partition("\0")
            if not separator:
                raise GitError("Could not parse batched file changes")
            result[sha] = self._parse_changes(raw.lstrip("\n"))
        return result

    @staticmethod
    def _parse_changes(raw: str) -> list[FileChange]:
        """Parse Git's NUL-delimited rename-aware numstat format."""
        parts = raw.split("\0")
        result: list[FileChange] = []
        index = 0
        while index < len(parts) and parts[index]:
            fields = parts[index].split("\t", 2)
            index += 1
            if len(fields) != 3:
                continue
            added, deleted, path = fields
            old_path: Optional[str] = None
            if not path and index + 1 < len(parts):
                old_path, path = parts[index], parts[index + 1]
                index += 2
            result.append(
                FileChange(
                    path=path,
                    old_path=old_path,
                    additions=0 if added == "-" else int(added),
                    deletions=0 if deleted == "-" else int(deleted),
                )
            )
        return result

    def text(self, revision: str, path: str) -> list[str]:
        """Read a text blob, returning no lines for binary or missing content."""
        try:
            value = self.run(self.root, "show", f"{revision}:{path}")
        except GitError:
            return []
        if "\x00" in value:
            return []
        return value.splitlines()

    def diff(self, parent: str, child: str, paths: Sequence[str]) -> str:
        """Return a zero-context diff for selected paths."""
        return self.run(
            self.root,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "-M",
            "--unified=0",
            parent,
            child,
            "--",
            *paths,
        )

    def blame(self, revision: str, path: str, ranges: Sequence[tuple[int, int]]) -> str:
        """Blame several inclusive ranges in one move/copy-aware call."""
        args = ["blame", "--line-porcelain", "-w", "-M", "-C"]
        ignore_revs = self.root / ".git-blame-ignore-revs"
        for start, end in ranges:
            args.append(f"-L{start},{end}")
        if not ignore_revs.is_file():
            return self.run(self.root, *args, revision, "--", path)
        try:
            return self.run(
                self.root,
                *args,
                "--ignore-revs-file=.git-blame-ignore-revs",
                revision,
                "--",
                path,
            )
        except GitError:
            return self.run(self.root, *args, revision, "--", path)
