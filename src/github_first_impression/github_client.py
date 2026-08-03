from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from . import __version__
from .models import RepositoryData

API_ORIGIN = "https://api.github.com"


class GitHubError(Exception):
    """A user-facing GitHub API error."""


@dataclass
class GitHubClient:
    timeout: float = 15.0
    token: str | None = None

    def _get(self, path: str, *, optional: bool = False) -> Any | None:
        url = f"{API_ORIGIN}{path}"
        if not path.startswith("/") or not url.startswith(f"{API_ORIGIN}/"):
            raise GitHubError("Refusing to request a URL outside GitHub's official REST API.")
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
                    "Repository not found. It may not exist or may be private."
                ) from exc
            if exc.code == 403 and remaining == "0":
                raise GitHubError(_rate_limit_message(exc.headers)) from exc
            if exc.code == 401:
                raise GitHubError("GitHub rejected the token. Check it and try again. Requests have stopped.") from exc
            raise GitHubError(f"GitHub API request failed (HTTP {exc.code}).") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise GitHubError(f"Could not connect to GitHub: {reason}") from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise GitHubError("GitHub returned a response that could not be read.") from exc

    def fetch_repository(self, owner: str, name: str) -> RepositoryData:
        base = f"/repos/{owner}/{name}"
        metadata = self._get(base)
        if not isinstance(metadata, dict):
            raise GitHubError("GitHub returned incomplete repository information.")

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
        if isinstance(tree_payload, dict):
            paths = [item["path"] for item in tree_payload.get("tree", []) if item.get("path")]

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
        )


def _rate_limit_message(headers: Any) -> str:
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
    return (
        "GitHub API rate limit exceeded.\n\n"
        f"The limit is expected to reset at:\n{reset_text}\n"
        f"{retry_line}\n"
        "You may wait until the reset time or set GITHUB_TOKEN to use GitHub's "
        "authenticated API limit. The program has stopped making requests."
    )
