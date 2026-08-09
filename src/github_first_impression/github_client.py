from __future__ import annotations

import base64
import http.client
import json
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
    ) -> Any | None:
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
            remaining = exc.headers.get("X-RateLimit-Remaining")
            if exc.code == 404 and optional:
                return None
            if exc.code in {404, 409} and contents:
                raise GitHubError(
                    ErrorCode.GITHUB_RESPONSE_INVALID,
                    "GitHub repository contents changed or could not be read reliably; scoring was not performed.",
                    True,
                ) from exc
            if exc.code == 404:
                raise GitHubError(
                    ErrorCode.REPOSITORY_NOT_FOUND,
                    "Repository not found. It may not exist, may be private, or you may not have access.",
                ) from exc
            if exc.code == 403 and remaining == "0":
                message, details = _rate_limit_error(exc.headers)
                raise GitHubError(ErrorCode.GITHUB_RATE_LIMIT, message, True, details) from exc
            if exc.code == 401:
                raise GitHubError(
                    ErrorCode.GITHUB_AUTHENTICATION_FAILED,
                    "GitHub rejected the token. Check it and try again. Requests have stopped.",
                ) from exc
            raise GitHubError(
                ErrorCode.GITHUB_API_ERROR,
                f"GitHub API request failed (HTTP {exc.code}).",
                exc.code >= 500,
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
        if release is not None and not isinstance(release, dict):
            raise GitHubError(ErrorCode.GITHUB_RESPONSE_INVALID, "GitHub returned invalid release information.", True)
        tags = self._get(f"{base}/tags?per_page=1")
        if not isinstance(tags, list):
            raise GitHubError(ErrorCode.GITHUB_RESPONSE_INVALID, "GitHub returned invalid tag information.", True)
        return RepositoryData(
            owner=owner,
            name=name,
            metadata=metadata,
            readme=readme,
            paths=paths,
            has_release=isinstance(release, dict),
            has_tags=bool(tags),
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

        def add(key: str, state: EvidenceState) -> None:
            sources[key].append(state)

        def current(key: str) -> EvidenceState:
            return combine_states(*sources[key])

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
            github = self._directory(base, ".github", branch)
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
            issue_directory = self._directory(base, ".github/ISSUE_TEMPLATE", branch)
            add("issue_template", file_state(issue_directory, issue_template_name))
        else:
            add("issue_template", issue_directory_state)

        if root_pr_state is EvidenceState.PRESENT and current("pr_template") is not EvidenceState.PRESENT:
            root_pr = self._directory(base, "PULL_REQUEST_TEMPLATE", branch)
            add("pr_template", file_state(root_pr, pull_request_template_name))
        elif root_pr_state is not EvidenceState.PRESENT:
            add("pr_template", root_pr_state)

        github_pr_state = (
            directory_state(github, "PULL_REQUEST_TEMPLATE") if github is not None else github_state
        )
        if github_pr_state is EvidenceState.PRESENT and current("pr_template") is not EvidenceState.PRESENT:
            github_pr = self._directory(base, ".github/PULL_REQUEST_TEMPLATE", branch)
            add("pr_template", file_state(github_pr, pull_request_template_name))
        elif github_pr_state is not EvidenceState.PRESENT:
            add("pr_template", github_pr_state)

        docs: DirectoryContents | None = None
        docs_keys = ("contributing", "security", "code_of_conduct", "pr_template")
        if docs_state is EvidenceState.PRESENT and any(
            current(key) is not EvidenceState.PRESENT for key in docs_keys
        ):
            docs = self._directory(base, "docs", branch)
            add("contributing", file_state(docs, exact_names(CONTRIBUTING_NAMES)))
            add("security", file_state(docs, exact_names(SECURITY_NAMES)))
            add("code_of_conduct", file_state(docs, exact_names(CODE_OF_CONDUCT_NAMES)))
            add("pr_template", file_state(docs, exact_names(PULL_REQUEST_TEMPLATE_NAMES)))
        elif docs_state is not EvidenceState.PRESENT:
            for key in docs_keys:
                add(key, docs_state)

        docs_pr_state = directory_state(docs, "PULL_REQUEST_TEMPLATE") if docs is not None else docs_state
        if docs_pr_state is EvidenceState.PRESENT and current("pr_template") is not EvidenceState.PRESENT:
            docs_pr = self._directory(base, "docs/PULL_REQUEST_TEMPLATE", branch)
            add("pr_template", file_state(docs_pr, pull_request_template_name))
        elif docs_pr_state is not EvidenceState.PRESENT:
            add("pr_template", docs_pr_state)

        evidence = {key: combine_states(*states) for key, states in sources.items()}
        paths = [entry.path for entry in root.entries]
        return evidence, paths


def _rate_limit_error(headers: Any) -> tuple[str, dict[str, Any]]:
    reset_text = "Unknown"
    raw_reset = headers.get("X-RateLimit-Reset")
    if raw_reset:
        try:
            reset_text = datetime.fromtimestamp(
                int(raw_reset), tz=timezone.utc
            ).astimezone().isoformat(sep=" ", timespec="seconds")
        except (ValueError, TypeError, OSError):
            pass
    retry_after = headers.get("Retry-After")
    retry_line = f"\nGitHub also returned Retry-After: {retry_after} seconds.\n" if retry_after else ""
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
    if retry_after:
        details["retry_after_seconds"] = int(retry_after) if str(retry_after).isdigit() else retry_after
    return message, details


def _decode_readme(payload: Any | None) -> str | None:
    if payload is None:
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), str):
        raise GitHubError(ErrorCode.GITHUB_RESPONSE_INVALID, "GitHub returned invalid README information.", True)
    try:
        compact = "".join(payload["content"].split())
        raw = base64.b64decode(compact, validate=True)
        return raw.decode("utf-8")
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise GitHubError(
            ErrorCode.GITHUB_RESPONSE_INVALID,
            "GitHub returned invalid README information.",
            True,
        ) from exc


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
