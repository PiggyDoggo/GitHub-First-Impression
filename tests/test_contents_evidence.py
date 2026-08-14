import base64
import io
import json
import urllib.error
from copy import deepcopy
from decimal import Decimal
from email.message import Message
from fractions import Fraction
from pathlib import PurePosixPath
from unittest.mock import patch
from urllib.parse import unquote

import pytest

from github_first_impression.analyzer import analyze
from github_first_impression.cli import main
from github_first_impression.errors import GitHubError
from github_first_impression.evidence import (
    CODE_OF_CONDUCT_NAMES,
    CONTRIBUTING_NAMES,
    LICENSE_NAMES,
    PULL_REQUEST_TEMPLATE_NAMES,
    SECURITY_NAMES,
    SCORED_FILE_KEYS,
    combine_states,
)
from github_first_impression.github_client import (
    API_ORIGIN,
    GitHubClient,
    _is_localizable_contents_error,
    _NOT_FOUND,
)
from github_first_impression.models import EvidenceState, LicenseDetectionState, RepositoryData
from github_first_impression.scoring import CHECK_IDS, SCORE_RULES, score
from github_first_impression.serialization import SCHEMA_VERSION, success_document


BASE = "/repos/acme/widget"


class ExplodingNumericStatus:
    def __eq__(self, other):
        raise AssertionError("invalid status reached an equality comparison")

    def __le__(self, other):
        raise AssertionError("invalid status reached a range comparison")


def entry(path, entry_type="file", *, submodule=False):
    result = {"name": PurePosixPath(path).name, "path": path, "type": entry_type}
    if submodule:
        result["submodule_git_url"] = "https://github.com/acme/dependency.git"
    return result


def make_layout(*items):
    directories = {"": {}}
    for item in items:
        if isinstance(item, str):
            path, entry_type, submodule = item, "file", False
        else:
            path, entry_type, submodule = item
        parts = path.split("/")
        for index in range(1, len(parts)):
            parent = "/".join(parts[: index - 1])
            directory_path = "/".join(parts[:index])
            directories.setdefault(parent, {})[parts[index - 1]] = entry(directory_path, "dir")
            directories.setdefault(directory_path, {})
        parent = "/".join(parts[:-1])
        directories.setdefault(parent, {})[parts[-1]] = entry(path, entry_type, submodule=submodule)
        if entry_type == "dir":
            directories.setdefault(path, {})
    return {path: list(children.values()) for path, children in directories.items()}


def http_error(status, *, payload=None, headers=None):
    body = None if payload is None else io.BytesIO(json.dumps(payload).encode())
    return urllib.error.HTTPError(
        f"{API_ORIGIN}{BASE}", status, "failure", headers or Message(), body,
    )


class HttpRouter:
    def __init__(self, layout, *, overrides=None):
        self.calls = []
        self.routes = {
            BASE: {
                "html_url": "https://github.com/acme/widget",
                "full_name": "acme/widget",
                "description": "A deterministic fixture repository description",
                "topics": [],
                "homepage": None,
                "default_branch": "main",
                "private": False,
                "archived": False,
                "pushed_at": "2026-08-01T00:00:00Z",
                "license": None,
            },
            f"{BASE}/readme": {
                "type": "file",
                "encoding": "base64",
                "content": base64.b64encode(b"# Widget").decode(),
            },
            f"{BASE}/releases/latest": http_error(404),
            f"{BASE}/tags?per_page=1": [],
        }
        for directory, payload in layout.items():
            suffix = f"/{directory}" if directory else ""
            self.routes[f"{BASE}/contents{suffix}?ref=main"] = payload
        self.routes.update(overrides or {})

    def __call__(self, request, *, timeout):
        path = request.full_url.removeprefix(API_ORIGIN)
        self.calls.append(path)
        payload = self.routes[path]
        if isinstance(payload, Exception):
            raise payload
        return io.BytesIO(json.dumps(payload).encode())


class RecordingClient(GitHubClient):
    def __init__(self, layout=None, *, overrides=None, api_overrides=None, license_value=None):
        super().__init__()
        self.layout = layout or {"": []}
        self.overrides = overrides or {}
        self.api_overrides = api_overrides or {}
        self.calls = []
        self.metadata = {
            "html_url": "https://github.com/acme/widget",
            "full_name": "acme/widget",
            "description": "A deterministic fixture repository description",
            "topics": [],
            "homepage": None,
            "default_branch": "main",
            "private": False,
            "archived": False,
            "pushed_at": "2026-08-01T00:00:00Z",
            "license": license_value,
        }

    def _get(self, path, *, optional=False, contents=False):
        self.calls.append(path)
        if path in self.api_overrides:
            payload = self.api_overrides[path]
            if isinstance(payload, Exception):
                raise payload
            return deepcopy(payload)
        if path == BASE:
            return deepcopy(self.metadata)
        if path == f"{BASE}/readme":
            return {
                "type": "file",
                "encoding": "base64",
                "content": base64.b64encode(b"# Widget").decode(),
            }
        if path == f"{BASE}/releases/latest":
            return _NOT_FOUND
        if path == f"{BASE}/tags?per_page=1":
            return []
        prefix = f"{BASE}/contents"
        if path.startswith(prefix):
            raw_path = path.partition("?")[0][len(prefix):].lstrip("/")
            directory = unquote(raw_path)
            payload = self.overrides.get(directory, self.layout.get(directory, []))
            if isinstance(payload, Exception):
                raise payload
            return deepcopy(payload)
        raise AssertionError(f"Unexpected request: {path}")


def collect(*paths, overrides=None, api_overrides=None, license_value=None):
    client = RecordingClient(
        make_layout(*paths),
        overrides=overrides,
        api_overrides=api_overrides,
        license_value=license_value,
    )
    return client.fetch_repository("acme", "widget"), client


def test_locked_candidate_name_sets_are_independent_and_exact():
    assert LICENSE_NAMES == {
        "license", "license.md", "license.txt", "license.rst",
        "licence", "licence.md", "licence.txt", "licence.rst",
        "copying", "copying.txt", "unlicense",
    }
    assert CONTRIBUTING_NAMES == {"contributing", "contributing.md", "contributing.rst"}
    assert SECURITY_NAMES == {"security.md"}
    assert CODE_OF_CONDUCT_NAMES == {
        "code_of_conduct", "code_of_conduct.md", "code_of_conduct.rst",
    }
    assert PULL_REQUEST_TEMPLATE_NAMES == {
        "pull_request_template", "pull_request_template.md", "pull_request_template.txt",
    }


@pytest.mark.parametrize("name", sorted(LICENSE_NAMES))
def test_license_candidates_are_root_only_and_case_insensitive(name):
    repository, _ = collect(name.swapcase())
    assert repository.file_evidence["license"] is EvidenceState.PRESENT


@pytest.mark.parametrize("directory", ["", ".github", "docs"])
@pytest.mark.parametrize("name", sorted(CONTRIBUTING_NAMES))
def test_contributing_candidates_in_every_locked_location(directory, name):
    repository, _ = collect("/".join(part for part in (directory, name.swapcase()) if part))
    assert repository.file_evidence["contributing"] is EvidenceState.PRESENT


@pytest.mark.parametrize("directory", ["", ".github", "docs"])
def test_security_candidate_in_every_locked_location(directory):
    path = "/".join(part for part in (directory, "sEcUrItY.Md") if part)
    repository, _ = collect(path)
    assert repository.file_evidence["security"] is EvidenceState.PRESENT


@pytest.mark.parametrize("directory", ["", ".github", "docs"])
@pytest.mark.parametrize("name", sorted(CODE_OF_CONDUCT_NAMES))
def test_code_of_conduct_candidates_in_every_locked_location(directory, name):
    repository, _ = collect("/".join(part for part in (directory, name.swapcase()) if part))
    assert repository.file_evidence["code_of_conduct"] is EvidenceState.PRESENT


@pytest.mark.parametrize("name", ["bug.md", "feature.yml", "BuG.MD", "FeAtUrE.YmL"])
def test_issue_template_candidates_are_direct_and_case_insensitive(name):
    repository, client = collect(f".github/ISSUE_TEMPLATE/{name}")
    assert repository.file_evidence["issue_template"] is EvidenceState.PRESENT
    assert not any(f"/contents/.github/ISSUE_TEMPLATE/{name}" in call for call in client.calls)


@pytest.mark.parametrize("directory", ["", ".github", "docs"])
@pytest.mark.parametrize("name", sorted(PULL_REQUEST_TEMPLATE_NAMES))
def test_single_pr_template_candidates_in_every_locked_location(directory, name):
    repository, _ = collect("/".join(part for part in (directory, name.swapcase()) if part))
    assert repository.file_evidence["pr_template"] is EvidenceState.PRESENT


@pytest.mark.parametrize(
    "directory",
    ["PULL_REQUEST_TEMPLATE", ".github/PULL_REQUEST_TEMPLATE", "docs/PULL_REQUEST_TEMPLATE"],
)
@pytest.mark.parametrize("name", ["feature.md", "release.txt", "FeAtUrE.MD", "ReLeAsE.TxT"])
def test_multiple_pr_template_candidates_are_direct_and_case_insensitive(directory, name):
    repository, _ = collect(f"{directory}/{name}")
    assert repository.file_evidence["pr_template"] is EvidenceState.PRESENT


@pytest.mark.parametrize("path, key", [
    ("vendor/SECURITY.md", "security"),
    ("nested/CONTRIBUTING.md", "contributing"),
    ("docs/nested/CODE_OF_CONDUCT.md", "code_of_conduct"),
    (".github/issue_template/bug.md", "issue_template"),
    (".GITHUB/ISSUE_TEMPLATE/bug.md", "issue_template"),
    ("Docs/SECURITY.md", "security"),
    ("root/ISSUE_TEMPLATE/bug.md", "issue_template"),
    ("ISSUE_TEMPLATE/bug.md", "issue_template"),
    ("docs/ISSUE_TEMPLATE/bug.md", "issue_template"),
    (".github/ISSUE_TEMPLATE/nested/bug.md", "issue_template"),
    ("PULL_REQUEST_TEMPLATE/nested/bug.md", "pr_template"),
])
def test_wrong_or_nested_locations_do_not_count(path, key):
    repository, _ = collect(path)
    assert repository.file_evidence[key] is EvidenceState.ABSENT


@pytest.mark.parametrize("path", [
    "pull_request_template/bug.md",
    ".github/pull_request_template/bug.md",
    "docs/Pull_Request_Template/bug.md",
])
def test_pr_template_directory_spelling_is_case_sensitive(path):
    repository, _ = collect(path)
    assert repository.file_evidence["pr_template"] is EvidenceState.ABSENT


@pytest.mark.parametrize("path, key", [
    ("SECURITY", "security"),
    ("SECURITY.rst", "security"),
    ("SECURITY.txt", "security"),
    ("CONTRIBUTING.txt", "contributing"),
    ("CODE_OF_CONDUCT.txt", "code_of_conduct"),
    ("CODE-OF-CONDUCT.md", "code_of_conduct"),
    ("CONDUCT.md", "code_of_conduct"),
    ("ISSUE_TEMPLATE.md", "issue_template"),
    (".github/ISSUE_TEMPLATE/config.yml", "issue_template"),
    (".github/ISSUE_TEMPLATE/CONFIG.YML", "issue_template"),
    (".github/ISSUE_TEMPLATE/bug.yaml", "issue_template"),
    (".github/ISSUE_TEMPLATE/bug.txt", "issue_template"),
    (".github/ISSUE_TEMPLATE/.md", "issue_template"),
    ("PULL_REQUEST_TEMPLATE/bug.rst", "pr_template"),
])
def test_excluded_names_and_extensions_do_not_count(path, key):
    repository, _ = collect(path)
    assert repository.file_evidence[key] is EvidenceState.ABSENT


@pytest.mark.parametrize("path", [
    "vendor/LICENSE",
    ".github/LICENSE.md",
    "docs/LICENSE.txt",
    "LICENSE-MIT",
    "LICENSE-APACHE",
    "COPYRIGHT",
    "LICENSES/MIT.txt",
])
def test_excluded_license_names_and_locations_do_not_count(path):
    repository, _ = collect(path)
    assert repository.file_evidence["license"] is EvidenceState.ABSENT


@pytest.mark.parametrize("entry_type, submodule", [
    ("dir", False),
    ("symlink", False),
    ("submodule", False),
    ("file", True),
])
def test_non_regular_security_entries_do_not_count(entry_type, submodule):
    repository, _ = collect(("SECURITY.md", entry_type, submodule))
    assert repository.file_evidence["security"] is EvidenceState.ABSENT


@pytest.mark.parametrize("path, key", [
    ("tests", "tests"),
    ("docs", "docs"),
    (".github", "workflows"),
    ("PULL_REQUEST_TEMPLATE", "pr_template"),
])
def test_contradictory_submodule_directory_cannot_prove_present_or_absent(path, key):
    repository, client = collect((path, "dir", True))
    assert repository.file_evidence[key] is EvidenceState.UNKNOWN
    if path == ".github":
        assert not any("/contents/.github?" in call for call in client.calls)


def test_contradictory_workflows_entry_is_unknown():
    repository, _ = collect((".github/workflows", "dir", True))
    assert repository.file_evidence["workflows"] is EvidenceState.UNKNOWN


def test_unrelated_contradictory_entry_does_not_overturn_independent_positive():
    repository, _ = collect("LICENSE", ("unrelated", "dir", True))
    assert repository.file_evidence["license"] is EvidenceState.PRESENT
    assert repository.file_evidence["security"] is EvidenceState.ABSENT


@pytest.mark.parametrize("path, entry_type, key", [
    ("LICENSE", "file", "license"),
    ("tests", "dir", "tests"),
    (".github", "dir", "workflows"),
    ("docs", "dir", "docs"),
])
def test_reverse_root_name_path_conflict_makes_path_side_unknown(path, entry_type, key):
    payload = [{"name": "unrelated", "path": path, "type": entry_type}]
    repository, _ = collect(overrides={"": payload})
    assert repository.file_evidence[key] is EvidenceState.UNKNOWN
    independent_key = "security" if path in {"LICENSE", "tests"} else "license"
    assert repository.file_evidence[independent_key] is EvidenceState.ABSENT


def test_name_and_path_sides_of_root_conflict_are_both_unknown():
    payload = [{"name": "LICENSE", "path": "tests", "type": "file"}]
    repository, _ = collect(overrides={"": payload})
    assert repository.file_evidence["license"] is EvidenceState.UNKNOWN
    assert repository.file_evidence["tests"] is EvidenceState.UNKNOWN
    assert repository.file_evidence["security"] is EvidenceState.ABSENT


def test_candidate_name_with_unrelated_direct_path_is_unknown():
    payload = [{"name": "LICENSE", "path": "unrelated", "type": "file"}]
    repository, _ = collect(overrides={"": payload})
    assert repository.file_evidence["license"] is EvidenceState.UNKNOWN
    assert repository.file_evidence["security"] is EvidenceState.ABSENT


@pytest.mark.parametrize("path, entry_type, key", [
    (".github/CONTRIBUTING.md", "file", "contributing"),
    (".github/SECURITY.md", "file", "security"),
    (".github/CODE_OF_CONDUCT.md", "file", "code_of_conduct"),
    (".github/workflows", "dir", "workflows"),
    (".github/ISSUE_TEMPLATE", "dir", "issue_template"),
    (".github/PULL_REQUEST_TEMPLATE", "dir", "pr_template"),
])
def test_reverse_github_name_path_conflict_is_scoped_to_path_side(path, entry_type, key):
    payload = [{"name": "unrelated", "path": path, "type": entry_type}]
    repository, _ = collect((".github", "dir", False), overrides={".github": payload})
    assert repository.file_evidence[key] is EvidenceState.UNKNOWN
    assert repository.file_evidence["license"] is EvidenceState.ABSENT


@pytest.mark.parametrize("directory, path, key", [
    (".github/ISSUE_TEMPLATE", ".github/ISSUE_TEMPLATE/bug.md", "issue_template"),
    ("PULL_REQUEST_TEMPLATE", "PULL_REQUEST_TEMPLATE/bug.md", "pr_template"),
    (
        ".github/PULL_REQUEST_TEMPLATE",
        ".github/PULL_REQUEST_TEMPLATE/bug.txt",
        "pr_template",
    ),
    ("docs/PULL_REQUEST_TEMPLATE", "docs/PULL_REQUEST_TEMPLATE/bug.md", "pr_template"),
])
def test_reverse_template_name_path_conflict_is_unknown(directory, path, key):
    payload = [{"name": "unrelated.rst", "path": path, "type": "file"}]
    repository, _ = collect((directory, "dir", False), overrides={directory: payload})
    assert repository.file_evidence[key] is EvidenceState.UNKNOWN
    assert repository.file_evidence["license"] is EvidenceState.ABSENT


@pytest.mark.parametrize("path", [
    "docs/ISSUE_TEMPLATE/bug.md",
    ".github/ISSUE_TEMPLATE/nested/bug.md",
    "vendor/bug.md",
    ".github/issue_template/bug.md",
    "/.github/ISSUE_TEMPLATE/bug.md",
    ".github/ISSUE_TEMPLATE/../bug.md",
])
def test_invalid_or_out_of_context_template_paths_do_not_pollute_by_basename(path):
    payload = [{"name": "unrelated.rst", "path": path, "type": "file"}]
    repository, _ = collect(
        (".github/ISSUE_TEMPLATE", "dir", False),
        overrides={".github/ISSUE_TEMPLATE": payload},
    )
    assert repository.file_evidence["issue_template"] is EvidenceState.ABSENT


def test_independent_present_overrides_conflict_from_another_locked_location():
    payload = [{
        "name": "unrelated",
        "path": ".github/CONTRIBUTING.md",
        "type": "file",
    }]
    repository, _ = collect(
        "CONTRIBUTING",
        (".github", "dir", False),
        overrides={".github": payload},
    )
    assert repository.file_evidence["contributing"] is EvidenceState.PRESENT


def test_parent_directory_absence_is_proved_without_child_404_probes():
    repository, client = collect()
    assert all(state is EvidenceState.ABSENT for state in repository.file_evidence.values())
    assert len(client.calls) == 5
    assert not any("ISSUE_TEMPLATE" in call or "PULL_REQUEST_TEMPLATE" in call for call in client.calls)


def test_parent_directory_wrong_type_is_absent_and_not_requested():
    repository, client = collect((".github", "file", False))
    assert repository.file_evidence["issue_template"] is EvidenceState.ABSENT
    assert not any("/contents/.github?" in call for call in client.calls)


def test_malformed_parent_entry_only_makes_related_evidence_unknown():
    malformed = [{"name": ".github", "path": "wrong/.github", "type": "dir"}]
    repository, _ = collect(overrides={"": malformed})
    assert repository.file_evidence["issue_template"] is EvidenceState.UNKNOWN
    assert repository.file_evidence["license"] is EvidenceState.ABSENT


def test_unscoped_malformed_entry_prevents_all_absence_proofs():
    repository, _ = collect(overrides={"": [None]})
    assert repository.file_evidence["license"] is EvidenceState.UNKNOWN
    assert repository.file_evidence["tests"] is EvidenceState.UNKNOWN


@pytest.mark.parametrize("payload", [
    {"name": "not-a-directory-list"},
    [{"name": "SECURITY.md", "path": "SECURITY.md"}],
    [entry("SECURITY.md"), entry("SECURITY.md", "dir")],
])
def test_invalid_or_contradictory_directory_shapes_are_unknown(payload):
    repository, _ = collect(overrides={"": payload})
    assert repository.file_evidence["security"] is EvidenceState.UNKNOWN


def test_exactly_one_thousand_root_entries_cannot_prove_absence():
    payload = [entry(f"filler-{index:04}.txt") for index in range(1_000)]
    repository, _ = collect(overrides={"": payload})
    assert repository.file_evidence["license"] is EvidenceState.UNKNOWN
    assert repository.file_evidence["security"] is EvidenceState.UNKNOWN


def test_positive_root_evidence_survives_one_thousand_entry_boundary():
    payload = [entry("LICENSE")] + [entry(f"filler-{index:04}.txt") for index in range(999)]
    repository, _ = collect(overrides={"": payload})
    assert repository.file_evidence["license"] is EvidenceState.PRESENT


def test_root_present_is_not_overturned_by_incomplete_github_directory():
    layout = make_layout("CONTRIBUTING", ".github/placeholder.txt")
    payload = [entry(f".github/filler-{index:04}.txt") for index in range(1_000)]
    client = RecordingClient(layout, overrides={".github": payload})
    repository = client.fetch_repository("acme", "widget")
    assert repository.file_evidence["contributing"] is EvidenceState.PRESENT
    assert repository.file_evidence["issue_template"] is EvidenceState.UNKNOWN


def test_positive_issue_evidence_survives_one_thousand_entry_boundary():
    layout = make_layout(".github/ISSUE_TEMPLATE/placeholder.md")
    payload = [entry(".github/ISSUE_TEMPLATE/bug.md")] + [
        entry(f".github/ISSUE_TEMPLATE/filler-{index:04}.txt") for index in range(999)
    ]
    client = RecordingClient(layout, overrides={".github/ISSUE_TEMPLATE": payload})
    repository = client.fetch_repository("acme", "widget")
    assert repository.file_evidence["issue_template"] is EvidenceState.PRESENT


def test_one_thousand_issue_entries_without_candidate_are_unknown():
    layout = make_layout(".github/ISSUE_TEMPLATE/placeholder.txt")
    payload = [entry(f".github/ISSUE_TEMPLATE/filler-{index:04}.txt") for index in range(1_000)]
    client = RecordingClient(layout, overrides={".github/ISSUE_TEMPLATE": payload})
    repository = client.fetch_repository("acme", "widget")
    assert repository.file_evidence["issue_template"] is EvidenceState.UNKNOWN


def test_present_is_not_overturned_by_unknown_state():
    assert combine_states(EvidenceState.PRESENT, EvidenceState.UNKNOWN) is EvidenceState.PRESENT


def test_partial_internal_evidence_is_unknown_instead_of_absent():
    repository = RepositoryData(
        "acme", "widget", {"archived": False}, "# Widget", [], False, False,
        file_evidence={"license": EvidenceState.ABSENT},
    )
    with pytest.raises(GitHubError, match="scoring was not performed"):
        analyze(repository)


def test_unreliable_default_branch_is_a_tool_error():
    client = RecordingClient(make_layout())
    client.metadata["default_branch"] = None
    with pytest.raises(GitHubError, match="default branch"):
        client.fetch_repository("acme", "widget")
    assert client.calls == [BASE]


def test_present_short_circuits_unneeded_docs_and_pr_directory_requests():
    repository, client = collect(
        "CONTRIBUTING",
        "SECURITY.md",
        "CODE_OF_CONDUCT",
        "PULL_REQUEST_TEMPLATE.md",
        ("docs", "dir", False),
        ("PULL_REQUEST_TEMPLATE", "dir", False),
    )
    assert repository.file_evidence["pr_template"] is EvidenceState.PRESENT
    assert not any("/contents/docs?" in call for call in client.calls)
    assert not any("/contents/PULL_REQUEST_TEMPLATE?" in call for call in client.calls)


def test_shared_github_directory_is_requested_for_other_unresolved_checks():
    repository, client = collect("CONTRIBUTING", (".github", "dir", False))
    assert repository.file_evidence["contributing"] is EvidenceState.PRESENT
    assert any("/contents/.github?" in call for call in client.calls)


def test_failed_root_pr_directory_is_rescued_by_later_github_template():
    error = GitHubError("github_network_error", "offline", True)
    repository, client = collect(
        ("PULL_REQUEST_TEMPLATE", "dir", False),
        ".github/PULL_REQUEST_TEMPLATE/valid.md",
        overrides={"PULL_REQUEST_TEMPLATE": error},
    )
    assert repository.file_evidence["pr_template"] is EvidenceState.PRESENT
    directory_calls = [call for call in client.calls if "/contents/" in call]
    assert len(directory_calls) == len(set(directory_calls))
    assert len(client.calls) <= 11


def test_rate_limited_pr_location_is_rescued_before_rate_error_is_resolved():
    error = GitHubError("github_rate_limit", "rate limited", True, _http_status=429)
    repository, client = collect(
        ("PULL_REQUEST_TEMPLATE", "dir", False),
        ".github/PULL_REQUEST_TEMPLATE/valid.md",
        overrides={"PULL_REQUEST_TEMPLATE": error},
    )
    assert repository.file_evidence["pr_template"] is EvidenceState.PRESENT
    assert any("/contents/.github/PULL_REQUEST_TEMPLATE?" in call for call in client.calls)


def test_unresolved_conditional_rate_limit_keeps_rate_limit_classification():
    error = GitHubError("github_rate_limit", "rate limited", True, _http_status=429)
    client = RecordingClient(
        make_layout(("PULL_REQUEST_TEMPLATE", "dir", False)),
        overrides={"PULL_REQUEST_TEMPLATE": error},
    )
    with pytest.raises(GitHubError) as caught:
        client.fetch_repository("acme", "widget")
    assert caught.value.code == "github_rate_limit"
    assert client.calls.count(f"{BASE}/contents/PULL_REQUEST_TEMPLATE?ref=main") == 1


def test_failed_earlier_pr_directory_is_rescued_by_docs_single_template():
    repository, client = collect(
        ("PULL_REQUEST_TEMPLATE", "dir", False),
        "docs/PULL_REQUEST_TEMPLATE.md",
        overrides={"PULL_REQUEST_TEMPLATE": {"not": "a directory list"}},
    )
    assert repository.file_evidence["pr_template"] is EvidenceState.PRESENT
    assert any("/contents/docs?" in call for call in client.calls)
    assert len(client.calls) <= 11


def test_failed_pr_location_with_reliable_later_absence_stays_unknown():
    error = GitHubError("github_response_invalid", "unavailable", True)
    repository, _ = collect(
        ("PULL_REQUEST_TEMPLATE", "dir", False),
        overrides={"PULL_REQUEST_TEMPLATE": error},
    )
    assert repository.file_evidence["pr_template"] is EvidenceState.UNKNOWN
    with pytest.raises(GitHubError, match="scoring was not performed"):
        analyze(repository)


def test_failed_shared_directory_preserves_present_but_leaves_other_checks_unknown():
    error = GitHubError("github_network_error", "offline", True)
    repository, client = collect(
        "CONTRIBUTING",
        (".github", "dir", False),
        overrides={".github": error},
    )
    assert repository.file_evidence["contributing"] is EvidenceState.PRESENT
    assert repository.file_evidence["workflows"] is EvidenceState.UNKNOWN
    assert repository.file_evidence["issue_template"] is EvidenceState.UNKNOWN
    directory_calls = [call for call in client.calls if "/contents/" in call]
    assert len(directory_calls) == len(set(directory_calls))
    assert len(client.calls) <= 11


@pytest.mark.parametrize("code, status", [
    ("github_network_error", None),
    ("github_api_error", 403),
    ("github_api_error", 500),
    ("github_response_invalid", None),
])
def test_allowlisted_conditional_errors_can_still_be_rescued(code, status):
    error = GitHubError(code, "conditional failure", True, _http_status=status)
    repository, client = collect(
        ("PULL_REQUEST_TEMPLATE", "dir", False),
        ".github/PULL_REQUEST_TEMPLATE/valid.md",
        overrides={"PULL_REQUEST_TEMPLATE": error},
    )
    assert repository.file_evidence["pr_template"] is EvidenceState.PRESENT
    assert client.calls.count(f"{BASE}/contents/PULL_REQUEST_TEMPLATE?ref=main") == 1


@pytest.mark.parametrize("status", [
    None,
    True,
    False,
    403.0,
    500.0,
    503.5,
    599.0,
    "403",
    "503",
    Decimal("503"),
    Fraction(503, 1),
    ExplodingNumericStatus(),
])
def test_non_integer_api_status_is_not_localizable(status):
    error = GitHubError("github_api_error", "invalid status", _http_status=status)
    assert _is_localizable_contents_error(error) is False


@pytest.mark.parametrize("code, status", [
    ("github_api_error", 403),
    ("github_api_error", 500),
    ("github_api_error", 503),
    ("github_api_error", 599),
    ("github_rate_limit", 403),
    ("github_rate_limit", 429),
    ("github_response_invalid", 404),
    ("github_response_invalid", 409),
    ("github_response_invalid", None),
    ("github_network_error", None),
])
def test_exact_code_and_integer_status_combinations_are_localizable(code, status):
    error = GitHubError(code, "approved combination", _http_status=status)
    assert _is_localizable_contents_error(error) is True


@pytest.mark.parametrize("code, status", [
    ("unknown_future_error", 403),
    ("unknown_future_error", 500),
    ("api_boundary_violation", 403),
    ("repository_not_found", 404),
    ("github_authentication_failed", 401),
    ("github_network_error", 403),
])
def test_unapproved_code_and_status_combinations_are_not_localizable(code, status):
    error = GitHubError(code, "unapproved combination", _http_status=status)
    assert _is_localizable_contents_error(error) is False


def test_internal_http_status_remains_keyword_only_and_absent_from_error_json(capsys):
    error = GitHubError("github_api_error", "failed", False, {"phase": "read"})
    assert error._http_status is None
    with pytest.raises(TypeError):
        GitHubError("github_api_error", "failed", False, {}, 403)

    client = RecordingClient(
        make_layout((".github", "dir", False)),
        overrides={
            ".github": GitHubError(
                "github_api_error",
                "failed",
                _http_status=400,
            ),
        },
    )
    with patch("github_first_impression.cli.GitHubClient", return_value=client):
        exit_code = main(["https://github.com/acme/widget", "--format", "json"])
    document = json.loads(capsys.readouterr().out)
    assert exit_code == 2
    assert document["error"]["details"] == {}
    assert "http_status" not in json.dumps(document)


def test_non_integer_status_stops_before_a_later_present_can_rescue_it():
    error = GitHubError("github_api_error", "invalid status", _http_status=503.5)
    client = RecordingClient(
        make_layout(
            ("PULL_REQUEST_TEMPLATE", "dir", False),
            ".github/PULL_REQUEST_TEMPLATE/valid.md",
        ),
        overrides={"PULL_REQUEST_TEMPLATE": error},
    )
    with pytest.raises(GitHubError) as caught:
        client.fetch_repository("acme", "widget")
    assert caught.value is error
    assert client.calls == [
        BASE,
        f"{BASE}/readme",
        f"{BASE}/contents?ref=main",
        f"{BASE}/contents/.github?ref=main",
        f"{BASE}/contents/PULL_REQUEST_TEMPLATE?ref=main",
    ]


@pytest.mark.parametrize("status", [400, 405, 418, 422])
def test_unapproved_first_conditional_http_status_is_global_tool_error(
    status, capsys, tmp_path,
):
    router = HttpRouter(
        make_layout((".github", "dir", False)),
        overrides={f"{BASE}/contents/.github?ref=main": http_error(status)},
    )
    output = tmp_path / "report.md"
    with (
        patch("urllib.request.urlopen", side_effect=router) as urlopen_mock,
        patch("github_first_impression.cli.score") as score_mock,
        patch("github_first_impression.cli.render_markdown") as markdown_mock,
    ):
        code = main([
            "https://github.com/acme/widget", "--format", "json",
            "--fail-under", "100", "--output", str(output),
        ])
    document = json.loads(capsys.readouterr().out)
    assert code == 2
    assert document["error"] == {
        "code": "github_api_error",
        "message": f"GitHub API request failed (HTTP {status}).",
        "retryable": False,
        "details": {},
    }
    assert document["result"]["score"] is None
    assert document["result"]["grade"] is None
    assert "categories" not in document
    assert "blocking_issues" not in document
    assert "warnings" not in document
    assert "http_status" not in json.dumps(document)
    assert not output.exists()
    score_mock.assert_not_called()
    markdown_mock.assert_not_called()
    assert urlopen_mock.call_count == 4
    assert router.calls == [
        BASE,
        f"{BASE}/readme",
        f"{BASE}/contents?ref=main",
        f"{BASE}/contents/.github?ref=main",
    ]


def test_unapproved_later_conditional_http_status_stops_before_possible_rescue():
    layout = make_layout(
        ("PULL_REQUEST_TEMPLATE", "dir", False),
        ".github/PULL_REQUEST_TEMPLATE/valid.md",
    )
    router = HttpRouter(
        layout,
        overrides={
            f"{BASE}/contents/PULL_REQUEST_TEMPLATE?ref=main": http_error(400),
        },
    )
    with patch("urllib.request.urlopen", side_effect=router) as urlopen_mock:
        with pytest.raises(GitHubError) as caught:
            GitHubClient().fetch_repository("acme", "widget")
    assert caught.value.code == "github_api_error"
    assert caught.value.retryable is False
    assert caught.value._http_status == 400
    assert urlopen_mock.call_count == 5
    assert router.calls == [
        BASE,
        f"{BASE}/readme",
        f"{BASE}/contents?ref=main",
        f"{BASE}/contents/.github?ref=main",
        f"{BASE}/contents/PULL_REQUEST_TEMPLATE?ref=main",
    ]
    assert f"{BASE}/contents/.github/PULL_REQUEST_TEMPLATE?ref=main" not in router.calls
    assert f"{BASE}/releases/latest" not in router.calls
    assert f"{BASE}/tags?per_page=1" not in router.calls


@pytest.mark.parametrize("status", [403, 404, 409, 500, 502, 503, 429])
def test_approved_conditional_http_status_can_be_rescued_by_later_present(status):
    layout = make_layout(
        ("PULL_REQUEST_TEMPLATE", "dir", False),
        ".github/PULL_REQUEST_TEMPLATE/valid.md",
    )
    payload = {"message": "Resource not accessible by integration"} if status == 403 else None
    router = HttpRouter(
        layout,
        overrides={
            f"{BASE}/contents/PULL_REQUEST_TEMPLATE?ref=main": http_error(
                status, payload=payload,
            ),
        },
    )
    with patch("urllib.request.urlopen", side_effect=router) as urlopen_mock:
        repository = GitHubClient().fetch_repository("acme", "widget")
    assert repository.file_evidence["pr_template"] is EvidenceState.PRESENT
    assert urlopen_mock.call_count == 8
    assert router.calls == [
        BASE,
        f"{BASE}/readme",
        f"{BASE}/contents?ref=main",
        f"{BASE}/contents/.github?ref=main",
        f"{BASE}/contents/PULL_REQUEST_TEMPLATE?ref=main",
        f"{BASE}/contents/.github/PULL_REQUEST_TEMPLATE?ref=main",
        f"{BASE}/releases/latest",
        f"{BASE}/tags?per_page=1",
    ]


def test_real_conditional_http_401_is_global_and_stops_requests():
    router = HttpRouter(
        make_layout((".github", "dir", False)),
        overrides={f"{BASE}/contents/.github?ref=main": http_error(401)},
    )
    with patch("urllib.request.urlopen", side_effect=router) as urlopen_mock:
        with pytest.raises(GitHubError) as caught:
            GitHubClient().fetch_repository("acme", "widget")
    assert caught.value.code == "github_authentication_failed"
    assert caught.value.retryable is False
    assert caught.value._http_status == 401
    assert urlopen_mock.call_count == 4
    assert router.calls == [
        BASE,
        f"{BASE}/readme",
        f"{BASE}/contents?ref=main",
        f"{BASE}/contents/.github?ref=main",
    ]


def test_approved_conditional_network_error_can_be_rescued_by_later_present():
    layout = make_layout(
        ("PULL_REQUEST_TEMPLATE", "dir", False),
        ".github/PULL_REQUEST_TEMPLATE/valid.md",
    )
    router = HttpRouter(
        layout,
        overrides={
            f"{BASE}/contents/PULL_REQUEST_TEMPLATE?ref=main": urllib.error.URLError(
                "offline",
            ),
        },
    )
    with patch("urllib.request.urlopen", side_effect=router) as urlopen_mock:
        repository = GitHubClient().fetch_repository("acme", "widget")
    assert repository.file_evidence["pr_template"] is EvidenceState.PRESENT
    assert urlopen_mock.call_count == 8
    assert router.calls[-3:] == [
        f"{BASE}/contents/.github/PULL_REQUEST_TEMPLATE?ref=main",
        f"{BASE}/releases/latest",
        f"{BASE}/tags?per_page=1",
    ]


def test_unresolved_conditional_http_429_preserves_rate_limit_provenance():
    router = HttpRouter(
        make_layout(("PULL_REQUEST_TEMPLATE", "dir", False)),
        overrides={
            f"{BASE}/contents/PULL_REQUEST_TEMPLATE?ref=main": http_error(429),
        },
    )
    with patch("urllib.request.urlopen", side_effect=router) as urlopen_mock:
        with pytest.raises(GitHubError) as caught:
            GitHubClient().fetch_repository("acme", "widget")
    assert caught.value.code == "github_rate_limit"
    assert caught.value.retryable is True
    assert caught.value._http_status == 429
    assert urlopen_mock.call_count == 4
    assert router.calls == [
        BASE,
        f"{BASE}/readme",
        f"{BASE}/contents?ref=main",
        f"{BASE}/contents/PULL_REQUEST_TEMPLATE?ref=main",
    ]


def test_first_conditional_authentication_failure_is_global_and_stops_requests(capsys):
    error = GitHubError("github_authentication_failed", "token rejected")
    client = RecordingClient(
        make_layout((".github", "dir", False)),
        overrides={".github": error},
    )
    with patch("github_first_impression.cli.GitHubClient", return_value=client):
        code = main(["https://github.com/acme/widget", "--format", "json"])
    document = json.loads(capsys.readouterr().out)
    assert code == 2
    assert document["error"]["code"] == "github_authentication_failed"
    assert document["error"]["retryable"] is False
    assert document["result"]["score"] is None
    assert document["result"]["grade"] is None
    assert client.calls == [
        BASE,
        f"{BASE}/readme",
        f"{BASE}/contents?ref=main",
        f"{BASE}/contents/.github?ref=main",
    ]


def test_later_conditional_authentication_failure_stops_remaining_requests():
    error = GitHubError("github_authentication_failed", "token rejected")
    client = RecordingClient(
        make_layout(
            (".github/ISSUE_TEMPLATE", "dir", False),
            ("PULL_REQUEST_TEMPLATE", "dir", False),
            ("docs", "dir", False),
        ),
        overrides={".github/ISSUE_TEMPLATE": error},
    )
    with pytest.raises(GitHubError) as caught:
        client.fetch_repository("acme", "widget")
    assert caught.value.code == "github_authentication_failed"
    assert client.calls == [
        BASE,
        f"{BASE}/readme",
        f"{BASE}/contents?ref=main",
        f"{BASE}/contents/.github?ref=main",
        f"{BASE}/contents/.github/ISSUE_TEMPLATE?ref=main",
    ]
    assert f"{BASE}/releases/latest" not in client.calls
    assert f"{BASE}/tags?per_page=1" not in client.calls


def test_minimum_normal_request_budget_is_five():
    _, client = collect()
    assert client.calls == [
        BASE,
        f"{BASE}/readme",
        f"{BASE}/contents?ref=main",
        f"{BASE}/releases/latest",
        f"{BASE}/tags?per_page=1",
    ]
    assert not any("git/trees" in call for call in client.calls)


def test_maximum_normal_request_budget_is_eleven():
    layout = make_layout(
        (".github/ISSUE_TEMPLATE", "dir", False),
        (".github/PULL_REQUEST_TEMPLATE", "dir", False),
        ("docs/PULL_REQUEST_TEMPLATE", "dir", False),
        ("PULL_REQUEST_TEMPLATE", "dir", False),
    )
    client = RecordingClient(layout)
    repository = client.fetch_repository("acme", "widget")
    assert all(state is not EvidenceState.UNKNOWN for state in repository.file_evidence.values())
    assert len(client.calls) == 11
    assert client.calls == [
        BASE,
        f"{BASE}/readme",
        f"{BASE}/contents?ref=main",
        f"{BASE}/contents/.github?ref=main",
        f"{BASE}/contents/.github/ISSUE_TEMPLATE?ref=main",
        f"{BASE}/contents/PULL_REQUEST_TEMPLATE?ref=main",
        f"{BASE}/contents/.github/PULL_REQUEST_TEMPLATE?ref=main",
        f"{BASE}/contents/docs?ref=main",
        f"{BASE}/contents/docs/PULL_REQUEST_TEMPLATE?ref=main",
        f"{BASE}/releases/latest",
        f"{BASE}/tags?per_page=1",
    ]
    assert not any("community/profile" in call for call in client.calls)
    assert not any(call.endswith((".md", ".yml", ".txt")) for call in client.calls)


def test_stable_schema_ids_weights_and_total_are_unchanged():
    expected = {
        "contributing_file_present": 2,
        "security_policy_present": 2,
        "code_of_conduct_present": 1,
        "issue_template_present": 1,
        "pull_request_template_present": 1,
    }
    actual = {
        CHECK_IDS[rule.key]: rule.points
        for rules in SCORE_RULES.values()
        for rule in rules
        if CHECK_IDS[rule.key] in expected
    }
    assert actual == expected
    assert sum(rule.points for rules in SCORE_RULES.values() for rule in rules) == 100
    assert SCHEMA_VERSION == "1.0"


def test_normal_output_shape_does_not_expose_internal_evidence_fields():
    repository, _ = collect("LICENSE")
    analysis = analyze(repository)
    document = success_document(analysis, score(analysis), threshold=None, report_path=None)
    assert set(document) == {
        "schema_version", "tool", "repository", "result", "categories",
        "blocking_issues", "warnings", "artifacts", "metadata",
    }
    encoded = json.dumps(document)
    assert "file_evidence" not in encoded
    assert "license_detection" not in encoded


def test_metadata_license_does_not_replace_root_file_evidence():
    detected = {"key": "mit", "name": "MIT License", "spdx_id": "MIT"}
    repository, _ = collect(license_value=detected)
    assert repository.license_detection is LicenseDetectionState.DETECTED
    assert repository.file_evidence["license"] is EvidenceState.ABSENT


@pytest.mark.parametrize("metadata_value, expected", [
    (None, LicenseDetectionState.NOT_DETECTED),
    ({"key": "mit", "name": "MIT License", "spdx_id": "MIT"}, LicenseDetectionState.DETECTED),
    ("MIT", LicenseDetectionState.UNKNOWN),
])
def test_metadata_license_is_an_independent_internal_fact(metadata_value, expected):
    repository, _ = collect(license_value=metadata_value)
    assert repository.license_detection is expected


def test_missing_metadata_license_is_unknown_without_affecting_file_score():
    client = RecordingClient(make_layout("LICENSE"))
    client.metadata.pop("license")
    repository = client.fetch_repository("acme", "widget")
    assert repository.license_detection is LicenseDetectionState.UNKNOWN
    assert repository.file_evidence["license"] is EvidenceState.PRESENT


@pytest.mark.parametrize("key, value", [
    ("description", 123),
    ("topics", None),
    ("homepage", []),
    ("archived", "false"),
    ("pushed_at", "not-a-date"),
])
def test_invalid_scoring_metadata_is_unknown_tool_evidence(key, value):
    client = RecordingClient(make_layout())
    client.metadata[key] = value
    with pytest.raises(GitHubError) as caught:
        client.fetch_repository("acme", "widget")
    assert caught.value.code == "github_response_invalid"


@pytest.mark.parametrize("private", [None, "false", 0])
def test_missing_or_invalid_private_metadata_stops_after_metadata(private):
    client = RecordingClient(make_layout())
    if private is None:
        client.metadata.pop("private")
    else:
        client.metadata["private"] = private
    with pytest.raises(GitHubError) as caught:
        client.fetch_repository("acme", "widget")
    assert caught.value.code == "github_response_invalid"
    assert client.calls == [BASE]


@pytest.mark.parametrize("private", [None, 1])
def test_literal_null_or_integer_one_private_metadata_is_invalid(private):
    client = RecordingClient(make_layout())
    client.metadata["private"] = private
    with pytest.raises(GitHubError) as caught:
        client.fetch_repository("acme", "widget")
    assert caught.value.code == "github_response_invalid"
    assert client.calls == [BASE]


def test_private_repository_is_structured_exit_two_and_stops_after_metadata(capsys):
    client = RecordingClient(make_layout())
    client.metadata["private"] = True
    with patch("github_first_impression.cli.GitHubClient", return_value=client):
        code = main([
            "https://github.com/acme/widget", "--format", "json", "--fail-under", "100",
        ])
    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert code == 2
    assert client.calls == [BASE]
    assert document["error"]["code"] == "invalid_input"
    assert "public repositories" in document["error"]["message"]
    assert document["result"]["score"] is None
    assert document["result"]["grade"] is None
    assert "categories" not in document
    assert "blocking_issues" not in document


@pytest.mark.parametrize("path, payload", [
    (f"{BASE}/readme", {"type": "dir", "encoding": "base64", "content": ""}),
    (f"{BASE}/readme", {"type": "file", "encoding": "none", "content": ""}),
    (f"{BASE}/readme", {"type": "file", "encoding": "base64"}),
    (f"{BASE}/readme", {"type": "file", "encoding": "base64", "content": None}),
    (f"{BASE}/readme", {"type": "file", "encoding": "base64", "content": 123}),
    (f"{BASE}/readme", {"type": "file", "encoding": "base64", "content": "%%%"}),
    (f"{BASE}/releases/latest", {}),
    (f"{BASE}/releases/latest", None),
    (f"{BASE}/releases/latest", []),
    (f"{BASE}/releases/latest", {"id": True, "tag_name": "v1"}),
    (f"{BASE}/releases/latest", {"id": "1", "tag_name": "v1"}),
    (f"{BASE}/releases/latest", {"id": 0, "tag_name": "v1"}),
    (f"{BASE}/tags?per_page=1", None),
    (f"{BASE}/tags?per_page=1", [None]),
    (f"{BASE}/tags?per_page=1", [{}]),
    (f"{BASE}/tags?per_page=1", [{"name": "v1"}]),
    (f"{BASE}/tags?per_page=1", [{"name": "v1", "commit": {"sha": 123}}]),
    (f"{BASE}/tags?per_page=1", {"name": "v1"}),
])
def test_malformed_fixed_scoring_response_is_structured_exit_two(
    path, payload, capsys, tmp_path,
):
    client = RecordingClient(make_layout(), api_overrides={path: payload})
    output = tmp_path / "report.md"
    with (
        patch("github_first_impression.cli.GitHubClient", return_value=client),
        patch("github_first_impression.cli.score") as score_mock,
    ):
        code = main([
            "https://github.com/acme/widget", "--format", "json", "--fail-under", "100",
            "--output", str(output),
        ])
    document = json.loads(capsys.readouterr().out)
    assert code == 2
    assert document["result"]["status"] == "error"
    assert document["result"]["score"] is None
    assert document["result"]["grade"] is None
    assert "categories" not in document
    assert "blocking_issues" not in document
    assert "warnings" not in document
    assert not output.exists()
    score_mock.assert_not_called()


def test_valid_release_and_first_tag_responses_remain_present():
    repository, _ = collect(api_overrides={
        f"{BASE}/releases/latest": {"id": 1, "tag_name": "v1.0.0"},
        f"{BASE}/tags?per_page=1": [
            {"name": "v1.0.0", "commit": {"sha": "abc123"}},
        ],
    })
    assert repository.has_release is True
    assert repository.has_tags is True


def test_reverse_path_conflict_is_structured_unknown_without_scoring(capsys, tmp_path):
    client = RecordingClient(
        make_layout(),
        overrides={"": [{"name": "unrelated", "path": "LICENSE", "type": "file"}]},
    )
    output = tmp_path / "report.md"
    with (
        patch("github_first_impression.cli.GitHubClient", return_value=client),
        patch("github_first_impression.cli.score") as score_mock,
        patch("github_first_impression.cli.render_markdown") as markdown_mock,
    ):
        code = main([
            "https://github.com/acme/widget", "--format", "json",
            "--fail-under", "100", "--output", str(output),
        ])
    document = json.loads(capsys.readouterr().out)
    assert code == 2
    assert document["result"]["status"] == "error"
    assert document["result"]["score"] is None
    assert document["result"]["grade"] is None
    assert "categories" not in document
    assert "blocking_issues" not in document
    assert "warnings" not in document
    assert "missing" not in document["error"]["message"].casefold()
    assert not output.exists()
    score_mock.assert_not_called()
    markdown_mock.assert_not_called()


def test_unknown_is_structured_exit_two_without_scoring_or_remediation(capsys, tmp_path):
    evidence = {key: EvidenceState.ABSENT for key in SCORED_FILE_KEYS}
    evidence["security"] = EvidenceState.UNKNOWN
    repository = RepositoryData(
        "acme", "widget", {"archived": False}, "# Widget", [], False, False,
        file_evidence=evidence,
    )
    output = tmp_path / "report.md"
    with (
        patch("github_first_impression.cli.GitHubClient.fetch_repository", return_value=repository),
        patch("github_first_impression.cli.score") as score_mock,
        patch("github_first_impression.cli.render_markdown") as markdown_mock,
    ):
        code = main([
            "https://github.com/acme/widget", "--format", "json", "--fail-under", "100",
            "--output", str(output),
        ])
    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert code == 2
    assert document["schema_version"] == "1.0"
    assert document["result"]["status"] == "error"
    assert document["result"]["score"] is None
    assert document["result"]["grade"] is None
    assert "categories" not in document
    assert "blocking_issues" not in document
    assert "warnings" not in document
    assert "Missing" not in document["error"]["message"]
    assert "missing" not in captured.err.casefold()
    assert not output.exists()
    score_mock.assert_not_called()
    markdown_mock.assert_not_called()
