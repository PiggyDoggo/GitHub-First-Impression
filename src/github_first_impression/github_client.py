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

from . import __version__
from .errors import ErrorCode, GitHubError
from .models import RepositoryData

API_ORIGIN = "https://api.github.com"


@dataclass
class GitHubClient:
    timeout: float = 15.0
    token: str | None = None

    def _get(self, path: str, *, optional: bool = False) -> Any | None:
        url = f"{API_ORIGIN}{path}"
        if not path.startswith("/") or not url.startswith(f"{API_ORIGIN}/"):
            raise GitHubError(ErrorCode.API_BOUNDARY_VIOLATION, "Refusing to request a URL outside GitHub's official REST API.")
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
            # Empty repositories commonly return 409 for tree/content endpoints.
            if exc.code in {404, 409} and optional:
                return None
            if exc.code == 404:
                raise GitHubError(
                    ErrorCode.REPOSITORY_NOT_FOUND,
                    "Repository not found. It may not exist, may be private, or you may not have access.",
                ) from exc
            if exc.code == 403 and remaining == "0":
                message, details = _rate_limit_error(exc.headers)
                raise GitHubError(ErrorCode.GITHUB_RATE_LIMIT, message, True, details) from exc
            if exc.code == 401:
                raise GitHubError(ErrorCode.GITHUB_AUTHENTICATION_FAILED, "GitHub rejected the token. Check it and try again. Requests have stopped.") from exc
            raise GitHubError(ErrorCode.GITHUB_API_ERROR, f"GitHub API request failed (HTTP {exc.code}).", exc.code >= 500) from exc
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
            raise GitHubError(ErrorCode.GITHUB_RESPONSE_INVALID, "GitHub returned a response that could not be read.", True) from exc

    def fetch_repository(self, owner: str, name: str) -> RepositoryData:
        base = f"/repos/{owner}/{name}"
        metadata = self._get(base)
        if not isinstance(metadata, dict):
            raise GitHubError(ErrorCode.GITHUB_RESPONSE_INVALID, "GitHub returned incomplete repository information.", True)

        readme_payload = self._get(f"{base}/readme", optional=True)
        readme: str | None = None
        if isinstance(readme_payload, dict) and readme_payload.get("content"):
            try:
                raw = base64.b64decode(readme_payload["content"], validate=False)
                readme = raw.decode("utf-8")
            except (ValueError, UnicodeDecodeError, TypeError):
                readme = None

        branch = metadata.get("default_branch")
        tree_payload = self._get(f"{base}/git/trees/{branch}?recursive=1", optional=True) if branch else None
        paths = []
        tree_truncated = False
        if isinstance(tree_payload, dict):
            paths = [item["path"] for item in tree_payload.get("tree", []) if item.get("path")]
            tree_truncated = bool(tree_payload.get("truncated"))

        release = self._get(f"{base}/releases/latest", optional=True)
        tags = self._get(f"{base}/tags?per_page=1", optional=True)
        return RepositoryData(
            owner=owner,
            name=name,
            metadata=metadata,
            readme=readme,
            paths=paths,
            has_release=isinstance(release, dict),
            has_tags=isinstance(tags, list) and bool(tags),
            tree_truncated=tree_truncated,
        )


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
