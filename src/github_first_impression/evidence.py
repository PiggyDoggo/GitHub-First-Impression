from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .models import EvidenceState


MAX_CONTENTS_ENTRIES = 1_000

LICENSE_NAMES = {
    "license",
    "license.md",
    "license.txt",
    "license.rst",
    "licence",
    "licence.md",
    "licence.txt",
    "licence.rst",
    "copying",
    "copying.txt",
    "unlicense",
}
CONTRIBUTING_NAMES = {"contributing", "contributing.md", "contributing.rst"}
SECURITY_NAMES = {"security.md"}
CODE_OF_CONDUCT_NAMES = {
    "code_of_conduct",
    "code_of_conduct.md",
    "code_of_conduct.rst",
}
PULL_REQUEST_TEMPLATE_NAMES = {
    "pull_request_template",
    "pull_request_template.md",
    "pull_request_template.txt",
}

CHANGELOG_NAMES = {
    "changelog",
    "changelog.md",
    "changelog.rst",
    "changelog.txt",
    "changes.md",
    "history.md",
}
DEPENDENCY_NAMES = {
    "requirements.txt",
    "requirements-dev.txt",
    "poetry.lock",
    "pipfile",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "cargo.lock",
    "go.sum",
    "composer.lock",
    "gemfile.lock",
}
PACKAGE_NAMES = {
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "package.json",
    "cargo.toml",
    "go.mod",
    "gemfile",
    "composer.json",
}
BUILD_NAMES = PACKAGE_NAMES | {
    "makefile",
    "cmakelists.txt",
    "dockerfile",
    "justfile",
    "build.gradle",
    "pom.xml",
}

SCORED_FILE_KEYS = {
    "license",
    "contributing",
    "tests",
    "workflows",
    "security",
    "code_of_conduct",
    "issue_template",
    "pr_template",
    "changelog",
    "docs",
    "examples",
    "dependencies",
    "build_config",
}


@dataclass(frozen=True)
class ContentEntry:
    name: str
    path: str
    type: str
    has_submodule_git_url: bool = False

    @property
    def is_regular_file(self) -> bool:
        return self.type == "file" and not self.has_submodule_git_url


@dataclass(frozen=True)
class DirectoryContents:
    path: str
    entries: tuple[ContentEntry, ...]
    reliable: bool
    complete: bool


def parse_directory(payload: Any, path: str) -> DirectoryContents:
    if not isinstance(payload, list):
        return DirectoryContents(path, (), False, False)

    reliable = len(payload) <= MAX_CONTENTS_ENTRIES
    entries: list[ContentEntry] = []
    seen_names: set[str] = set()
    for raw in payload:
        entry = _parse_entry(raw, path)
        if entry is None or entry.name in seen_names:
            reliable = False
        else:
            entries.append(entry)
            seen_names.add(entry.name)
    complete = reliable and len(payload) < MAX_CONTENTS_ENTRIES
    return DirectoryContents(path, tuple(entries), reliable, complete)


def file_state(
    contents: DirectoryContents,
    matches: Callable[[str], bool],
) -> EvidenceState:
    if contents.reliable and any(entry.is_regular_file and matches(entry.name) for entry in contents.entries):
        return EvidenceState.PRESENT
    return EvidenceState.ABSENT if contents.complete else EvidenceState.UNKNOWN


def named_directory_state(contents: DirectoryContents, names: set[str]) -> EvidenceState:
    lowered = frozenset(names)
    if contents.reliable and any(
        entry.type == "dir" and entry.name.casefold() in lowered
        for entry in contents.entries
    ):
        return EvidenceState.PRESENT
    return EvidenceState.ABSENT if contents.complete else EvidenceState.UNKNOWN


def directory_state(contents: DirectoryContents, name: str) -> EvidenceState:
    if not contents.reliable:
        return EvidenceState.UNKNOWN
    for entry in contents.entries:
        if entry.name == name:
            return EvidenceState.PRESENT if entry.type == "dir" else EvidenceState.ABSENT
    return EvidenceState.ABSENT if contents.complete else EvidenceState.UNKNOWN


def combine_states(*states: EvidenceState) -> EvidenceState:
    if EvidenceState.PRESENT in states:
        return EvidenceState.PRESENT
    if states and all(state is EvidenceState.ABSENT for state in states):
        return EvidenceState.ABSENT
    return EvidenceState.UNKNOWN


def exact_names(names: set[str]) -> Callable[[str], bool]:
    lowered = frozenset(names)
    return lambda name: name.casefold() in lowered


def issue_template_name(name: str) -> bool:
    lowered = name.casefold()
    if lowered == "config.yml":
        return False
    stem, separator, extension = lowered.rpartition(".")
    return bool(stem and separator and extension in {"md", "yml"})


def pull_request_template_name(name: str) -> bool:
    lowered = name.casefold()
    stem, separator, extension = lowered.rpartition(".")
    return bool(stem and separator and extension in {"md", "txt"})


def _parse_entry(raw: Any, directory: str) -> ContentEntry | None:
    if not isinstance(raw, dict):
        return None
    name = raw.get("name")
    path = raw.get("path")
    entry_type = raw.get("type")
    if (
        not isinstance(name, str)
        or not name
        or "/" in name
        or not isinstance(path, str)
        or entry_type not in {"file", "dir", "symlink", "submodule"}
    ):
        return None
    expected_path = f"{directory}/{name}" if directory else name
    if path != expected_path:
        return None
    has_submodule_url = "submodule_git_url" in raw
    if has_submodule_url and not isinstance(raw.get("submodule_git_url"), str):
        return None
    return ContentEntry(name, path, entry_type, has_submodule_url)
