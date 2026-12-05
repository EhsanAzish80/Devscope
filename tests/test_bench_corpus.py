from __future__ import annotations

from collections import Counter

from devscope.bench.corpus import load_corpus, validate_corpus


def test_p3_corpus_proposal_meets_approval_gates() -> None:
    corpus = load_corpus()
    assert validate_corpus(corpus) == []
    assert corpus["status"] in {"proposal-awaiting-approval", "approved"}


def test_p3_corpus_has_the_required_language_and_merge_style_spread() -> None:
    repos = load_corpus()["repositories"]
    assert Counter(repo["language"] for repo in repos) == {
        "Python": 15,
        "TypeScript/JavaScript": 12,
        "Go": 8,
        "Swift": 8,
        "Rust": 7,
    }
    styles = Counter(style for repo in repos for style in repo["merge_styles"])
    assert all(styles[style] >= 10 for style in ("merge", "squash", "rebase"))


def test_p3_corpus_excludes_ambiguous_ticket_workflows() -> None:
    names = {repo["repo"] for repo in load_corpus()["repositories"]}
    assert "django/django" not in names


def test_replacement_swift_repositories_have_active_benchmark_windows() -> None:
    repos = {repo["repo"]: repo for repo in load_corpus()["repositories"]}
    replacements = {
        "swiftlang/sourcekit-lsp",
        "swiftlang/swift-package-manager",
        "apple/swift-collections",
    }
    assert all(repos[name]["window_commits"] >= 1_000 for name in replacements)
