from __future__ import annotations

import re

from .errors import ErrorCode, GitHubError
from .evidence import (
    BUILD_NAMES,
    CHANGELOG_NAMES,
    DEPENDENCY_NAMES,
    PACKAGE_NAMES,
    SCORED_FILE_KEYS,
)
from .models import Analysis, RepositoryData


INSTALL_RE = re.compile(r"(?im)^#{1,6}\s*(installation|install|getting started|setup)\b|(?:pip|npm|yarn|pnpm|cargo)\s+install\b")
USAGE_RE = re.compile(r"(?im)^#{1,6}\s*(usage|quick ?start|example|examples)\b")
LICENSE_RE = re.compile(r"(?im)^#{1,6}\s*(license|licence)\b|\bMIT License\b")
CONTRIB_RE = re.compile(r"(?im)^#{1,6}\s*(contributing|contribution)\b")
IMAGE_RE = re.compile(r"!\[[^]]*\]\([^)]+\)|<img\b", re.I)
LINK_RE = re.compile(r"(?<!!)\[[^]]+\]\([^)]+\)|https?://", re.I)
CODE_RE = re.compile(r"```|~~~")
INSTALL_COMMAND_RE = re.compile(r"(?im)^\s*(?:\$\s*)?(pip(?:3)? install|python -m pip install|npm (?:i|install)|yarn add|pnpm add|cargo install)\s+\S+")
INSTALL_NEGATION_RE = re.compile(r"(?i)\b(?:no installation is required|installation (?:is|will be) not (?:available|required|supported)|no install(?:ation)? instructions?)\b")
USAGE_NEGATION_RE = re.compile(r"(?i)\b(?:no usage examples?|has no usage examples?|usage examples? (?:are|is|will be) not (?:available|provided)|no examples? yet)\b")
LICENSE_NEGATION_RE = re.compile(r"(?i)\b(?:license information will be added later|no licen[cs]e (?:is )?(?:provided|available)|currently unlicensed)\b")
CONTRIB_NEGATION_RE = re.compile(r"(?i)\b(?:contributions? (?:are|is) (?:currently )?not accepted|not accepting contributions?|no contributions?)\b")

def _has_root_named(paths: list[str], names: set[str]) -> bool:
    return any("/" not in path.rstrip("/") and path.rstrip("/").casefold() in names for path in paths)


def _evidence(repo: RepositoryData, key: str, fallback: bool) -> bool:
    state = repo.file_evidence.get(key)
    return state.value == "present" if state is not None else fallback


def analyze(repo: RepositoryData) -> Analysis:
    unknown = sorted(
        key for key in SCORED_FILE_KEYS
        if repo.file_evidence
        and (
            repo.file_evidence.get(key) is None
            or repo.file_evidence[key].value == "unknown"
        )
    )
    if unknown:
        raise GitHubError(
            ErrorCode.GITHUB_RESPONSE_INVALID,
            "GitHub repository contents were incomplete or could not be trusted; scoring was not performed.",
        )

    text = repo.readme or ""
    paths = repo.paths
    description = (repo.metadata.get("description") or "").strip()
    word_count = len(re.findall(r"\b\w+\b", text, re.UNICODE))
    lines = len(text.splitlines())
    install_guidance = bool(INSTALL_RE.search(text)) and not bool(INSTALL_NEGATION_RE.search(text))
    usage_guidance = bool(USAGE_RE.search(text)) and not bool(USAGE_NEGATION_RE.search(text))
    checks = {
        "description_present": bool(description),
        "description_clear": 20 <= len(description) <= 160,
        "topics": bool(repo.metadata.get("topics")),
        "homepage": bool(repo.metadata.get("homepage")),
        "readme": bool(text.strip()),
        "readme_h1": bool(re.search(r"(?m)^#\s+\S", text)),
        "readme_structure": bool(re.search(r"(?m)^#\s+\S", text)) and len(re.findall(r"(?m)^##\s+\S", text)) >= 2,
        "readme_install": install_guidance,
        "readme_usage": usage_guidance,
        "readme_code": bool(CODE_RE.search(text)),
        "readme_image": bool(IMAGE_RE.search(text)),
        "readme_license": bool(LICENSE_RE.search(text)) and not bool(LICENSE_NEGATION_RE.search(text)),
        "readme_contributing": bool(CONTRIB_RE.search(text)) and not bool(CONTRIB_NEGATION_RE.search(text)),
        "readme_links": bool(LINK_RE.search(text)),
        "readme_adequate": word_count >= 100,
        "readme_too_short": bool(text) and word_count < 100,
        "readme_too_long": word_count > 3000,
        "license": _evidence(repo, "license", False),
        "contributing": _evidence(repo, "contributing", False),
        "changelog": _evidence(repo, "changelog", _has_root_named(paths, CHANGELOG_NAMES)),
        "code_of_conduct": _evidence(repo, "code_of_conduct", False),
        "security": _evidence(repo, "security", False),
        "workflows": _evidence(repo, "workflows", False),
        "issue_template": _evidence(repo, "issue_template", False),
        "pr_template": _evidence(repo, "pr_template", False),
        "docs": _evidence(repo, "docs", _has_root_named(paths, {"docs"})),
        "examples": _evidence(repo, "examples", _has_root_named(paths, {"example", "examples"})),
        "tests": _evidence(repo, "tests", _has_root_named(paths, {"test", "tests", "spec", "specs"})),
        "dependencies": _evidence(repo, "dependencies", _has_root_named(paths, DEPENDENCY_NAMES)),
        "build_config": _evidence(repo, "build_config", _has_root_named(paths, BUILD_NAMES)),
        "package_config": _has_root_named(paths, PACKAGE_NAMES),
        "release": repo.has_release,
        "tags": repo.has_tags,
        "install_command": install_guidance and bool(INSTALL_COMMAND_RE.search(text)),
        "minimal_example": usage_guidance and bool(CODE_RE.search(text)),
        "recently_updated": _recent_enough(repo.metadata.get("pushed_at")),
        "not_archived": not bool(repo.metadata.get("archived")),
    }
    return Analysis(repo, checks, {"readme_words": word_count, "readme_lines": lines})


def _recent_enough(value: str | None) -> bool:
    if not value:
        return False
    from datetime import datetime, timezone
    try:
        updated = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - updated).days <= 730
    except ValueError:
        return False
