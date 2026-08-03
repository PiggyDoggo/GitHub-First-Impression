from __future__ import annotations

import argparse
import json
import os
import re
import sys
import traceback
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from . import __version__
from .analyzer import analyze
from .errors import ErrorCode, GitHubError, ToolError, error_from_exception
from .exit_codes import ExitCode
from .github_client import GitHubClient
from .report import render_markdown, render_terminal
from .scoring import score
from .serialization import error_document, success_document


class AgentArgumentParser(argparse.ArgumentParser):
    """Keep argparse diagnostics on stderr and JSON errors on stdout."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.active_argv: list[str] = []

    def error(self, message: str) -> None:
        if _json_requested(self.active_argv):
            error = ToolError(ErrorCode.INVALID_INPUT, message)
            _print_json(error_document(error, threshold=_threshold_from_argv(self.active_argv)))
            self.print_usage(sys.stderr)
            print(f"Error: {message}", file=sys.stderr)
            raise SystemExit(ExitCode.TOOL_ERROR)
        super().error(message)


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


def build_parser() -> AgentArgumentParser:
    parser = AgentArgumentParser(
        description="Rule-based audit of one public repository using GitHub's official REST API."
    )
    parser.add_argument("repository_url", help="Single public GitHub repository URL")
    parser.add_argument("--output", help="Markdown report path; use - to disable it (text default: first-impression-report.md)")
    parser.add_argument("--format", choices=("text", "json"), default="text", help="Output format: text or json (default: %(default)s)")
    parser.add_argument("--fail-under", metavar="SCORE", help="Fail the quality gate below an integer score from 0 to 100")
    parser.add_argument("--token", help="Optional GitHub token (prefer the GITHUB_TOKEN environment variable)")
    parser.add_argument("--verbose", action="store_true", help="Show the full score breakdown")
    parser.add_argument("--debug", action="store_true", help="Show detailed exceptions with token redaction")
    return parser


def resolve_token(cli_token: str | None) -> str | None:
    """Resolve a token without logging, persisting, or transforming it."""
    return cli_token if cli_token is not None else os.environ.get("GITHUB_TOKEN")


def validate_threshold(value: str | int | None) -> int | None:
    if value is None:
        return None
    try:
        threshold = int(value)
    except (TypeError, ValueError) as exc:
        raise ToolError(ErrorCode.INVALID_THRESHOLD, "--fail-under must be an integer from 0 to 100.") from exc
    if str(threshold) != str(value) or not 0 <= threshold <= 100:
        raise ToolError(ErrorCode.INVALID_THRESHOLD, "--fail-under must be an integer from 0 to 100.")
    return threshold


def run(args: argparse.Namespace) -> int:
    owner, name = parse_github_url(args.repository_url)
    token = resolve_token(args.token)
    repository = GitHubClient(token=token).fetch_repository(owner, name)
    analysis = analyze(repository)
    result = score(analysis)
    markdown = render_markdown(analysis, result)
    report_path = args.output
    if report_path is None and args.format == "text":
        report_path = "first-impression-report.md"
    if report_path == "-":
        report_path = None
    if report_path is not None:
        Path(report_path).write_text(markdown, encoding="utf-8")
    document = success_document(analysis, result, threshold=args.fail_under, report_path=report_path)
    if args.format == "json":
        _print_json(document)
    else:
        print(render_terminal(analysis, result, verbose=args.verbose))
        if report_path is not None:
            print(f"\nMarkdown report written to {report_path}")
    if document["result"]["status"] == "fail":
        return ExitCode.QUALITY_GATE_FAILED
    return ExitCode.PASS


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    parser.active_argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(argv)
    try:
        args.fail_under = validate_threshold(args.fail_under)
        return run(args)
    except GitHubError as exc:
        return _render_error(args, exc)
    except Exception as exc:
        return _render_error(args, error_from_exception(exc))


def _render_error(args: argparse.Namespace, error: ToolError) -> int:
    if args.format == "json":
        try:
            _print_json(error_document(error, threshold=args.fail_under if isinstance(args.fail_under, int) else None))
        except Exception:
            generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
            print(f'{{"schema_version":"1.0","tool":{{"name":"github-first-impression","version":"{__version__}"}},"result":{{"status":"error","score":null,"grade":null,"threshold":null}},"error":{{"code":"json_serialization_error","message":"Could not serialize the error result.","retryable":false,"details":{{}}}},"metadata":{{"generated_at":"{generated_at}","api":"GitHub REST API"}}}}')
    print(f"Error: {error}", file=sys.stderr)
    if args.debug:
        _print_safe_traceback(resolve_token(args.token))
    return ExitCode.TOOL_ERROR


def _print_safe_traceback(token: str | None) -> None:
    rendered = "".join(traceback.format_exception(*sys.exc_info()))
    if token:
        rendered = rendered.replace(token, "[REDACTED]")
    print(rendered, file=sys.stderr, end="")


def _print_json(document: dict[str, object]) -> None:
    try:
        rendered = json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ToolError(ErrorCode.JSON_SERIALIZATION_ERROR, "Could not serialize the JSON result.") from exc
    print(rendered)


def _json_requested(argv: list[str]) -> bool:
    for index, item in enumerate(argv):
        if item == "--format" and index + 1 < len(argv):
            return argv[index + 1] != "text"
        if item.startswith("--format="):
            return item.partition("=")[2] != "text"
    return False


def _threshold_from_argv(argv: list[str]) -> int | None:
    for index, item in enumerate(argv):
        raw = None
        if item == "--fail-under" and index + 1 < len(argv):
            raw = argv[index + 1]
        elif item.startswith("--fail-under="):
            raw = item.partition("=")[2]
        if raw is not None:
            try:
                value = int(raw)
            except ValueError:
                return None
            return value if 0 <= value <= 100 else None
    return None
