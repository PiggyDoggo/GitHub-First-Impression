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
    list_complete: bool = False
    uncertain_names: frozenset[str] = frozenset()
    has_unscoped_errors: bool = False


def parse_directory(payload: Any, path: str) -> DirectoryContents:
    if not isinstance(payload, list):
        return DirectoryContents(path, (), False, False, False, frozenset(), True)

    within_limit = len(payload) <= MAX_CONTENTS_ENTRIES
    list_complete = len(payload) < MAX_CONTENTS_ENTRIES
    reliable = within_limit
    entries: list[ContentEntry] = []
    seen_names: set[str] = set()
    uncertain_names: set[str] = set()
    has_unscoped_errors = False
    for raw in payload:
        entry, uncertain_name = _parse_entry(raw, path)
        if entry is None:
            reliable = False
            if uncertain_name is None:
                has_unscoped_errors = True
            else:
                uncertain_names.add(uncertain_name)
        elif entry.name in seen_names:
            reliable = False
            uncertain_names.add(entry.name)
        else:
            entries.append(entry)
            seen_names.add(entry.name)
    complete = reliable and list_complete
    return DirectoryContents(
        path,
        tuple(entries),
        reliable,
        complete,
        list_complete,
        frozenset(uncertain_names),
        has_unscoped_errors,
    )


def file_state(
    contents: DirectoryContents,
    matches: Callable[[str], bool],
) -> EvidenceState:
    if any(
        entry.is_regular_file
        and entry.name not in contents.uncertain_names
        and matches(entry.name)
        for entry in contents.entries
    ):
        return EvidenceState.PRESENT
    return (
        EvidenceState.ABSENT
        if _can_prove_absence(contents, matches)
        else EvidenceState.UNKNOWN
    )


def named_directory_state(contents: DirectoryContents, names: set[str]) -> EvidenceState:
    lowered = frozenset(names)
    matches = lambda name: name.casefold() in lowered
    if any(
        entry.type == "dir"
        and entry.name not in contents.uncertain_names
        and matches(entry.name)
        for entry in contents.entries
    ):
        return EvidenceState.PRESENT
    return EvidenceState.ABSENT if _can_prove_absence(contents, matches) else EvidenceState.UNKNOWN


def directory_state(contents: DirectoryContents, name: str) -> EvidenceState:
    if name in contents.uncertain_names:
        return EvidenceState.UNKNOWN
    for entry in contents.entries:
        if entry.name == name:
            return EvidenceState.PRESENT if entry.type == "dir" else EvidenceState.ABSENT
    return (
        EvidenceState.ABSENT
        if _can_prove_absence(contents, lambda candidate: candidate == name)
        else EvidenceState.UNKNOWN
    )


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


def _can_prove_absence(
    contents: DirectoryContents,
    matches: Callable[[str], bool],
) -> bool:
    return (
        contents.list_complete
        and not contents.has_unscoped_errors
        and not any(matches(name) for name in contents.uncertain_names)
    )


def _parse_entry(raw: Any, directory: str) -> tuple[ContentEntry | None, str | None]:
    if not isinstance(raw, dict):
        return None, None
    name = raw.get("name")
    path = raw.get("path")
    entry_type = raw.get("type")
    if not isinstance(name, str) or not name or "/" in name:
        return None, None
    if not isinstance(path, str) or entry_type not in {"file", "dir", "symlink", "submodule"}:
        return None, name
    expected_path = f"{directory}/{name}" if directory else name
    if path != expected_path:
        return None, name
    has_submodule_url = "submodule_git_url" in raw
    if has_submodule_url:
        submodule_url = raw.get("submodule_git_url")
        if not isinstance(submodule_url, str) or not submodule_url:
            return None, name
        if entry_type not in {"file", "submodule"}:
            return None, name
    return ContentEntry(name, path, entry_type, has_submodule_url), None
