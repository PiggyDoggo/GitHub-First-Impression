from __future__ import annotations

import argparse
import os
import re
import sys
import traceback
from pathlib import Path
from urllib.parse import urlparse

from .analyzer import analyze
from .github_client import GitHubClient, GitHubError
from .report import render_markdown, render_terminal
from .scoring import score


def parse_github_url(value: str) -> tuple[str, str]:
    try:
        parsed = urlparse(value)
    except ValueError as exc:
        raise ValueError("Invalid GitHub URL.") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.netloc.lower() not in {"github.com", "www.github.com"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Use a public repository URL like https://github.com/owner/repository.")
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) != 2:
        raise ValueError("The URL must point to a repository: https://github.com/owner/repository.")
    owner, name = parts
    name = re.sub(r"\.git$", "", name, flags=re.I)
    if not owner or not name or not all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in (owner, name)):
        raise ValueError("The GitHub owner or repository name contains invalid characters.")
    return owner, name


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Rule-based audit of one public repository using GitHub's official REST API."
    )
    parser.add_argument("repository_url", help="Single public GitHub repository URL")
    parser.add_argument("--output", default="first-impression-report.md", help="Markdown report path (default: %(default)s)")
    parser.add_argument("--token", help="Optional GitHub token (prefer the GITHUB_TOKEN environment variable)")
    parser.add_argument("--verbose", action="store_true", help="Show the full score breakdown")
    parser.add_argument("--debug", action="store_true", help="Show detailed exceptions with token redaction")
    return parser


def resolve_token(cli_token: str | None) -> str | None:
    """Resolve a token without logging, persisting, or transforming it."""
    return cli_token if cli_token is not None else os.environ.get("GITHUB_TOKEN")


def run(args: argparse.Namespace) -> int:
    owner, name = parse_github_url(args.repository_url)
    token = resolve_token(args.token)
    repository = GitHubClient(token=token).fetch_repository(owner, name)
    analysis = analyze(repository)
    result = score(analysis)
    markdown = render_markdown(analysis, result)
    Path(args.output).write_text(markdown, encoding="utf-8")
    print(render_terminal(analysis, result, verbose=args.verbose))
    print(f"\nMarkdown report written to {args.output}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except (ValueError, GitHubError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        if args.debug:
            _print_safe_traceback(resolve_token(args.token))
        return 2
    except Exception as exc:
        print("Error: An unexpected problem prevented the audit from completing.", file=sys.stderr)
        if args.debug:
            _print_safe_traceback(resolve_token(args.token))
        return 2


def _print_safe_traceback(token: str | None) -> None:
    rendered = "".join(traceback.format_exception(*sys.exc_info()))
    if token:
        rendered = rendered.replace(token, "[REDACTED]")
    print(rendered, file=sys.stderr, end="")
