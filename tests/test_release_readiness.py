import io
import json
import tomllib
from pathlib import Path
from unittest.mock import patch

from github_first_impression import __version__
from github_first_impression.cli import build_parser
from github_first_impression.github_client import GitHubClient


ROOT = Path(__file__).resolve().parents[1]


class JsonResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_changelog_is_declared_for_source_distribution():
    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
    assert "include CHANGELOG.md" in manifest
    assert (ROOT / "CHANGELOG.md").is_file()


def test_readme_uses_honest_release_positioning():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    lowered = readme.lower()
    assert "scrape github" not in lowered
    assert "crawl github" not in lowered
    assert "not a code-quality, security, popularity, or maintainability guarantee" in lowered
    assert "bounded total of 5–11 requests" in readme
    assert "does not recursively traverse the repository" in readme
    assert "community profile api" in lowered


def test_package_version_matches_user_agent():
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version_attr = metadata["tool"]["setuptools"]["dynamic"]["version"]["attr"]
    assert metadata["project"]["dynamic"] == ["version"]
    assert version_attr == "github_first_impression._version.VERSION"
    assert __version__ == "0.3.0"
    payload = JsonResponse(json.dumps({}).encode())
    with patch("urllib.request.urlopen", return_value=payload) as mocked:
        GitHubClient()._get("/repos/example/repository")
    assert mocked.call_args.args[0].get_header("User-agent") == f"github-first-impression/{__version__}"


def test_cli_help_states_public_official_api_boundary():
    help_text = build_parser().format_help()
    assert "public repository" in help_text
    assert "official REST API" in help_text
    assert "--token" in help_text
    assert "--verbose" in help_text
    assert "--output" in help_text
    assert "token redaction" in help_text
