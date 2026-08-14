from __future__ import annotations

import base64
import binascii
import http.client
import json
import re
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from . import __version__
from .errors import ErrorCode, GitHubError
from .evidence import (
    BUILD_NAMES,
    CHANGELOG_NAMES,
    CODE_OF_CONDUCT_NAMES,
    CONTRIBUTING_NAMES,
    DEPENDENCY_NAMES,
    LICENSE_NAMES,
    PULL_REQUEST_TEMPLATE_NAMES,
    SECURITY_NAMES,
    SCORED_FILE_KEYS,
    DirectoryContents,
    combine_states,
    directory_state,
    exact_names,
    file_state,
    issue_template_name,
    named_directory_state,
    parse_directory,
    pull_request_template_name,
)
from .models import EvidenceState, LicenseDetectionState, RepositoryData

API_ORIGIN = "https://api.github.com"
_NOT_FOUND = object()
# Retry-After is surfaced as a JSON integer. The conventional maximum for
# integers safely represented by IEEE-754 keeps values exact for common JSON
# consumers while bounding parsing to 16 ASCII digits without inventing a
# GitHub protocol limit.
_MAX_RETRY_AFTER_SECONDS = (1 << 53) - 1
_MAX_RETRY_AFTER_DIGITS = 16
# A 16-digit bound comfortably includes normal Unix epoch values while keeping
# untrusted reset parsing independent of Python's integer-string digit limit.
_MAX_RATE_LIMIT_RESET_DIGITS = 16
_RATE_LIMIT_MESSAGE_PATTERNS = (
    re.compile(
        r"api rate limit (?:has been )?(?:exceeded|triggered)"
        r"(?: for (?:\d{1,3}\.){3}\d{1,3})?[.!]?",
        re.I,
    ),
    re.compile(
        r"secondary rate limit (?:has been )?(?:exceeded|triggered)[.!]?",
        re.I,
    ),
    re.compile(
        r"(?:you have|the caller has|this request(?: has)?) "
        r"(?:exceeded|triggered) (?:an? |the )?(?:api|secondary) rate limit[.!]?",
        re.I,
    ),
    re.compile(
        r"(?:you have|the caller has|this request(?: has)?) triggered "
        r"(?:an? |the )?abuse detection mechanism[.!]?",
        re.I,
    ),
)


@dataclass
class GitHubClient:
    timeout: float = 15.0
    token: str | None = None

    def _get(
        self,
        path: str,
        *,
        optional: bool = False,
        contents: bool = False,
    ) -> Any:
        url = f"{API_ORIGIN}{path}"
        if not path.startswith("/") or not url.startswith(f"{API_ORIGIN}/"):
            raise GitHubError(
                ErrorCode.API_BOUNDARY_VIOLATION,
                "Refusing to request a URL outside GitHub's official REST API.",
            )
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": f"github-first-impression/{__version__}",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            headers = exc.headers or {}
            remaining = headers.get("X-RateLimit-Remaining")
            retry_after = _parse_retry_after_header(headers.get("Retry-After"))
            if exc.code == 404 and optional:
                return _NOT_FOUND
            if exc.code in {404, 409} and contents:
                raise GitHubError(
                    ErrorCode.GITHUB_RESPONSE_INVALID,
                    "GitHub repository contents changed or could not be read reliably; scoring was not performed.",
                    True,
                    _http_status=exc.code,
                ) from exc
            if exc.code == 404:
                raise GitHubError(
                    ErrorCode.REPOSITORY_NOT_FOUND,
                    "Repository not found. It may not exist, may be private, or you may not have access.",
                    _http_status=exc.code,
                ) from exc
            if _is_rate_limit_error(exc, remaining, retry_after):
                message, details = _rate_limit_error(headers, retry_after)
                raise GitHubError(
                    ErrorCode.GITHUB_RATE_LIMIT,
                    message,
                    True,
                    details,
                    _http_status=exc.code,
                ) from exc
            if exc.code == 401:
                raise GitHubError(
                    ErrorCode.GITHUB_AUTHENTICATION_FAILED,
                    "GitHub rejected the token. Check it and try again. Requests have stopped.",
                    _http_status=exc.code,
                ) from exc
            raise GitHubError(
                ErrorCode.GITHUB_API_ERROR,
                f"GitHub API request failed (HTTP {exc.code}).",
                exc.code >= 500,
                _http_status=exc.code,
            ) from exc
        except http.client.IncompleteRead as exc:
            raise GitHubError(
                ErrorCode.GITHUB_NETWORK_ERROR,
                "GitHub returned an incomplete response while reading repository data.",
                True,
            ) from exc
        except (
            urllib.error.URLError,
            http.client.RemoteDisconnected,
            ConnectionResetError,
            ConnectionAbortedError,
            BrokenPipeError,
            TimeoutError,
            ssl.SSLError,
        ) as exc:
            reason = getattr(exc, "reason", exc)
            raise GitHubError(ErrorCode.GITHUB_NETWORK_ERROR, f"Could not connect to GitHub: {reason}", True) from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise GitHubError(
                ErrorCode.GITHUB_RESPONSE_INVALID,
                "GitHub returned a response that could not be read.",
                True,
            ) from exc

    def fetch_repository(self, owner: str, name: str) -> RepositoryData:
        base = f"/repos/{owner}/{name}"
        metadata = self._get(base)
        if not isinstance(metadata, dict):
            raise GitHubError(
                ErrorCode.GITHUB_RESPONSE_INVALID,
                "GitHub returned incomplete repository information.",
                True,
            )
        _validate_public_repository(metadata)
        _validate_scoring_metadata(metadata)

        branch = metadata.get("default_branch")
        if not isinstance(branch, str) or not branch:
            raise GitHubError(
                ErrorCode.GITHUB_RESPONSE_INVALID,
                "GitHub did not provide a reliable default branch; scoring was not performed.",
            )

        readme_payload = self._get(f"{base}/readme", optional=True)
        readme = _decode_readme(readme_payload)

        encoded_branch = quote(branch, safe="")
        root = self._directory(base, "", encoded_branch)
        evidence, paths = self._collect_file_evidence(base, encoded_branch, root)

        release = self._get(f"{base}/releases/latest", optional=True)
        has_release = _has_release(release)
        tags = self._get(f"{base}/tags?per_page=1")
        has_tags = _has_tags(tags)
        return RepositoryData(
            owner=owner,
            name=name,
            metadata=metadata,
            readme=readme,
            paths=paths,
            has_release=has_release,
            has_tags=has_tags,
            file_evidence=evidence,
            license_detection=_license_detection(metadata),
        )

    def _directory(self, base: str, path: str, branch: str) -> DirectoryContents:
        encoded_path = quote(path, safe="/")
        suffix = f"/{encoded_path}" if encoded_path else ""
        payload = self._get(f"{base}/contents{suffix}?ref={branch}", contents=True)
        return parse_directory(payload, path)

    def _collect_file_evidence(
        self,
        base: str,
        branch: str,
        root: DirectoryContents,
    ) -> tuple[dict[str, EvidenceState], list[str]]:
        sources: dict[str, list[EvidenceState]] = {key: [] for key in SCORED_FILE_KEYS}
        rate_failures: list[tuple[GitHubError, frozenset[str]]] = []

        def add(key: str, state: EvidenceState) -> None:
            sources[key].append(state)

        def current(key: str) -> EvidenceState:
            return combine_states(*sources[key])

        def conditional(path: str, affected_keys: tuple[str, ...]) -> DirectoryContents:
            try:
                return self._directory(base, path, branch)
            except GitHubError as exc:
                if not _is_localizable_contents_error(exc):
                    raise
                if exc.code == ErrorCode.GITHUB_RATE_LIMIT:
                    rate_failures.append((exc, frozenset(affected_keys)))
                return DirectoryContents(path, (), False, False, False, frozenset(), True)

        add("license", file_state(root, exact_names(LICENSE_NAMES)))
        add("contributing", file_state(root, exact_names(CONTRIBUTING_NAMES)))
        add("security", file_state(root, exact_names(SECURITY_NAMES)))
        add("code_of_conduct", file_state(root, exact_names(CODE_OF_CONDUCT_NAMES)))
        add("pr_template", file_state(root, exact_names(PULL_REQUEST_TEMPLATE_NAMES)))
        add("changelog", file_state(root, exact_names(CHANGELOG_NAMES)))
        add("dependencies", file_state(root, exact_names(DEPENDENCY_NAMES)))
        add("build_config", file_state(root, exact_names(BUILD_NAMES)))
        add("tests", named_directory_state(root, {"test", "tests", "spec", "specs"}))
        add("docs", named_directory_state(root, {"docs", "doc", "documentation"}))
        add("examples", named_directory_state(root, {"example", "examples"}))

        github_state = directory_state(root, ".github")
        docs_state = directory_state(root, "docs")
        root_pr_state = directory_state(root, "PULL_REQUEST_TEMPLATE")

        github: DirectoryContents | None = None
        if github_state is EvidenceState.PRESENT:
            github = conditional(
                ".github",
                (
                    "contributing", "security", "code_of_conduct", "pr_template",
                    "workflows", "issue_template",
                ),
            )
            add("contributing", file_state(github, exact_names(CONTRIBUTING_NAMES)))
            add("security", file_state(github, exact_names(SECURITY_NAMES)))
            add("code_of_conduct", file_state(github, exact_names(CODE_OF_CONDUCT_NAMES)))
            add("pr_template", file_state(github, exact_names(PULL_REQUEST_TEMPLATE_NAMES)))
            add("workflows", directory_state(github, "workflows"))
        else:
            for key in ("contributing", "security", "code_of_conduct", "pr_template", "workflows"):
                add(key, github_state)

        issue_directory_state = (
            directory_state(github, "ISSUE_TEMPLATE") if github is not None else github_state
        )
        if issue_directory_state is EvidenceState.PRESENT:
            issue_directory = conditional(".github/ISSUE_TEMPLATE", ("issue_template",))
            add("issue_template", file_state(issue_directory, issue_template_name))
        else:
            add("issue_template", issue_directory_state)

        if root_pr_state is EvidenceState.PRESENT and current("pr_template") is not EvidenceState.PRESENT:
            root_pr = conditional("PULL_REQUEST_TEMPLATE", ("pr_template",))
            add("pr_template", file_state(root_pr, pull_request_template_name))
        elif root_pr_state is not EvidenceState.PRESENT:
            add("pr_template", root_pr_state)

        github_pr_state = (
            directory_state(github, "PULL_REQUEST_TEMPLATE") if github is not None else github_state
        )
        if github_pr_state is EvidenceState.PRESENT and current("pr_template") is not EvidenceState.PRESENT:
            github_pr = conditional(".github/PULL_REQUEST_TEMPLATE", ("pr_template",))
            add("pr_template", file_state(github_pr, pull_request_template_name))
        elif github_pr_state is not EvidenceState.PRESENT:
            add("pr_template", github_pr_state)

        docs: DirectoryContents | None = None
        docs_keys = ("contributing", "security", "code_of_conduct", "pr_template")
        if docs_state is EvidenceState.PRESENT and any(
            current(key) is not EvidenceState.PRESENT for key in docs_keys
        ):
            docs = conditional("docs", docs_keys)
            add("contributing", file_state(docs, exact_names(CONTRIBUTING_NAMES)))
            add("security", file_state(docs, exact_names(SECURITY_NAMES)))
            add("code_of_conduct", file_state(docs, exact_names(CODE_OF_CONDUCT_NAMES)))
            add("pr_template", file_state(docs, exact_names(PULL_REQUEST_TEMPLATE_NAMES)))
        elif docs_state is not EvidenceState.PRESENT:
            for key in docs_keys:
                add(key, docs_state)

        docs_pr_state = directory_state(docs, "PULL_REQUEST_TEMPLATE") if docs is not None else docs_state
        if docs_pr_state is EvidenceState.PRESENT and current("pr_template") is not EvidenceState.PRESENT:
            docs_pr = conditional("docs/PULL_REQUEST_TEMPLATE", ("pr_template",))
            add("pr_template", file_state(docs_pr, pull_request_template_name))
        elif docs_pr_state is not EvidenceState.PRESENT:
            add("pr_template", docs_pr_state)

        evidence = {key: combine_states(*states) for key, states in sources.items()}
        for error, affected_keys in rate_failures:
            if any(evidence[key] is EvidenceState.UNKNOWN for key in affected_keys):
                raise error
        paths = [entry.path for entry in root.entries]
        return evidence, paths


def _rate_limit_error(
    headers: Any,
    retry_after: int | None,
) -> tuple[str, dict[str, Any]]:
    reset_text = (
        _format_rate_limit_reset_header(headers.get("X-RateLimit-Reset"))
        or "Unknown"
    )
    retry_line = (
        f"\nGitHub also returned Retry-After: {retry_after} seconds.\n"
        if retry_after is not None
        else ""
    )
    message = (
        "GitHub API rate limit exceeded.\n\n"
        f"The limit is expected to reset at:\n{reset_text}\n"
        f"{retry_line}\n"
        "You may wait until the reset time or set GITHUB_TOKEN to use GitHub's "
        "authenticated API limit. The program has stopped making requests."
    )
    details: dict[str, Any] = {}
    if reset_text != "Unknown":
        details["reset_at"] = reset_text.replace(" ", "T", 1)
    if retry_after is not None:
        details["retry_after_seconds"] = retry_after
    return message, details


def _is_rate_limit_error(
    exc: urllib.error.HTTPError,
    remaining: Any,
    retry_after: int | None,
) -> bool:
    if exc.code == 429:
        return True
    if exc.code != 403:
        return False
    if _is_zero_header(remaining):
        return True
    if retry_after is not None:
        return True
    try:
        raw = exc.read(65_537)
        if not isinstance(raw, bytes) or len(raw) > 65_536:
            return False
        payload = json.loads(raw)
    except (AttributeError, OSError, TypeError, ValueError, UnicodeDecodeError):
        return False
    if not isinstance(payload, dict) or not isinstance(payload.get("message"), str):
        return False
    message = " ".join(payload["message"].split())
    return any(pattern.fullmatch(message) for pattern in _RATE_LIMIT_MESSAGE_PATTERNS)


def _is_localizable_contents_error(error: GitHubError) -> bool:
    code = str(error.code)
    status = error._http_status
    if status is not None and type(status) is not int:
        return False
    if code == ErrorCode.GITHUB_NETWORK_ERROR.value:
        return status is None
    if code == ErrorCode.GITHUB_RESPONSE_INVALID.value:
        return status is None or status in {404, 409}
    if code == ErrorCode.GITHUB_RATE_LIMIT.value:
        return status in {403, 429}
    if code == ErrorCode.GITHUB_API_ERROR.value:
        return status == 403 or (status is not None and 500 <= status <= 599)
    return False


def _is_zero_header(value: Any) -> bool:
    return isinstance(value, str) and value.strip() == "0"


def _format_rate_limit_reset_header(value: Any) -> str | None:
    if type(value) is not str:
        return None
    normalized = value.strip(" \t")
    if (
        not 1 <= len(normalized) <= _MAX_RATE_LIMIT_RESET_DIGITS
        or any(character < "0" or character > "9" for character in normalized)
    ):
        return None
    try:
        return datetime.fromtimestamp(
            int(normalized), tz=timezone.utc
        ).astimezone().isoformat(sep=" ", timespec="seconds")
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def _parse_retry_after_header(value: Any) -> int | None:
    if type(value) is not str:
        return None
    normalized = value.strip(" \t")
    if (
        not 1 <= len(normalized) <= _MAX_RETRY_AFTER_DIGITS
        or any(character < "0" or character > "9" for character in normalized)
    ):
        return None
    try:
        seconds = int(normalized)
    except (ValueError, OverflowError):
        return None
    return seconds if seconds <= _MAX_RETRY_AFTER_SECONDS else None


def _decode_readme(payload: Any) -> str | None:
    if payload is _NOT_FOUND:
        return None
    if (
        not isinstance(payload, dict)
        or payload.get("type") != "file"
        or payload.get("encoding") != "base64"
        or not isinstance(payload.get("content"), str)
    ):
        raise GitHubError(ErrorCode.GITHUB_RESPONSE_INVALID, "GitHub returned invalid README information.", True)
    try:
        compact = "".join(payload["content"].split())
        raw = base64.b64decode(compact, validate=True)
        return raw.decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError, TypeError) as exc:
        raise GitHubError(
            ErrorCode.GITHUB_RESPONSE_INVALID,
            "GitHub returned invalid README information.",
            True,
        ) from exc


def _has_release(payload: Any) -> bool:
    if payload is _NOT_FOUND:
        return False
    if (
        not isinstance(payload, dict)
        or isinstance(payload.get("id"), bool)
        or not isinstance(payload.get("id"), int)
        or payload["id"] <= 0
        or not isinstance(payload.get("tag_name"), str)
        or not payload["tag_name"]
    ):
        raise GitHubError(ErrorCode.GITHUB_RESPONSE_INVALID, "GitHub returned invalid release information.", True)
    return True


def _has_tags(payload: Any) -> bool:
    if not isinstance(payload, list):
        raise GitHubError(ErrorCode.GITHUB_RESPONSE_INVALID, "GitHub returned invalid tag information.", True)
    if not payload:
        return False
    first = payload[0]
    commit = first.get("commit") if isinstance(first, dict) else None
    if (
        not isinstance(first, dict)
        or not isinstance(first.get("name"), str)
        or not first["name"]
        or not isinstance(commit, dict)
        or not isinstance(commit.get("sha"), str)
        or not commit["sha"]
    ):
        raise GitHubError(ErrorCode.GITHUB_RESPONSE_INVALID, "GitHub returned invalid tag information.", True)
    return True


def _validate_public_repository(metadata: dict[str, Any]) -> None:
    private = metadata.get("private")
    if not isinstance(private, bool):
        raise GitHubError(
            ErrorCode.GITHUB_RESPONSE_INVALID,
            "GitHub did not provide reliable repository visibility information.",
            True,
        )
    if private:
        raise GitHubError(
            ErrorCode.INVALID_INPUT,
            "GitHub First Impression only analyzes public repositories.",
        )


def _license_detection(metadata: dict[str, Any]) -> LicenseDetectionState:
    if "license" not in metadata:
        return LicenseDetectionState.UNKNOWN
    value = metadata["license"]
    if value is None:
        return LicenseDetectionState.NOT_DETECTED
    if isinstance(value, dict) and all(isinstance(value.get(key), str) for key in ("key", "name", "spdx_id")):
        return LicenseDetectionState.DETECTED
    return LicenseDetectionState.UNKNOWN


def _validate_scoring_metadata(metadata: dict[str, Any]) -> None:
    nullable_strings = ("description", "homepage", "pushed_at")
    if any(
        key not in metadata
        or metadata[key] is not None and not isinstance(metadata[key], str)
        for key in nullable_strings
    ):
        raise GitHubError(
            ErrorCode.GITHUB_RESPONSE_INVALID,
            "GitHub returned incomplete repository information.",
            True,
        )
    topics = metadata.get("topics")
    if not isinstance(topics, list) or any(not isinstance(topic, str) for topic in topics):
        raise GitHubError(ErrorCode.GITHUB_RESPONSE_INVALID, "GitHub returned incomplete repository information.", True)
    if not isinstance(metadata.get("archived"), bool):
        raise GitHubError(ErrorCode.GITHUB_RESPONSE_INVALID, "GitHub returned incomplete repository information.", True)
    pushed_at = metadata["pushed_at"]
    if pushed_at is not None:
        try:
            datetime.fromisoformat(pushed_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise GitHubError(
                ErrorCode.GITHUB_RESPONSE_INVALID,
                "GitHub returned invalid repository timestamps.",
                True,
            ) from exc
