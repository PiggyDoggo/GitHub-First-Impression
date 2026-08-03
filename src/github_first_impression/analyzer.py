from __future__ import annotations

import re
from pathlib import PurePosixPath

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

DEPENDENCY_NAMES = {
    "requirements.txt", "requirements-dev.txt", "poetry.lock", "pipfile", "package-lock.json",
    "yarn.lock", "pnpm-lock.yaml", "cargo.lock", "go.sum", "composer.lock", "gemfile.lock",
}
PACKAGE_NAMES = {"pyproject.toml", "setup.py", "setup.cfg", "package.json", "cargo.toml", "go.mod", "gemfile", "composer.json"}
BUILD_NAMES = PACKAGE_NAMES | {"makefile", "cmakelists.txt", "dockerfile", "justfile", "build.gradle", "pom.xml"}


def _has_named(paths: list[str], stems: set[str], *, directory: bool = False) -> bool:
    lowered = [p.lower().rstrip("/") for p in paths]
    if directory:
        return any(p.split("/")[0] in stems for p in lowered)
    return any(PurePosixPath(p).name in stems for p in lowered)


def _has_prefix(paths: list[str], prefixes: tuple[str, ...]) -> bool:
    lowered = [p.lower() for p in paths]
    return any(any(p == prefix or p.startswith(prefix + "/") for prefix in prefixes) for p in lowered)


def analyze(repo: RepositoryData) -> Analysis:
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
        "license": _has_named(paths, {"license", "license.md", "license.rst", "license.txt", "licence", "licence.md", "copying"}),
        "contributing": _has_named(paths, {"contributing", "contributing.md", "contributing.rst", "contributing.txt"}),
        "changelog": _has_named(paths, {"changelog", "changelog.md", "changelog.rst", "changelog.txt", "changes.md", "history.md"}),
        "code_of_conduct": _has_named(paths, {"code_of_conduct.md", "code_of_conduct.rst", "code_of_conduct.txt", "code-of-conduct.md", "conduct.md"}),
        "security": _has_named(paths, {"security.md", "security.rst", "security.txt"}),
        "workflows": _has_prefix(paths, (".github/workflows",)),
        "issue_template": _has_prefix(paths, (".github/issue_template",)) or _has_named(paths, {"issue_template.md"}),
        "pr_template": _has_named(paths, {"pull_request_template.md"}),
        "docs": _has_named(paths, {"docs", "doc", "documentation"}, directory=True),
        "examples": _has_named(paths, {"example", "examples"}, directory=True),
        "tests": _has_named(paths, {"test", "tests", "spec", "specs"}, directory=True),
        "dependencies": _has_named(paths, DEPENDENCY_NAMES),
        "build_config": _has_named(paths, BUILD_NAMES),
        "package_config": _has_named(paths, PACKAGE_NAMES),
        "release": repo.has_release,
        "tags": repo.has_tags,
        "install_command": install_guidance and bool(INSTALL_COMMAND_RE.search(text)),
        "minimal_example": usage_guidance and bool(CODE_RE.search(text)),
        "recently_updated": _recent_enough(repo.metadata.get("pushed_at")),
        "not_archived": not bool(repo.metadata.get("archived")),
        "tree_truncated": repo.tree_truncated,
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
