import re
import tomllib
from pathlib import Path

from github_first_impression import __version__
from github_first_impression.serialization import SCHEMA_VERSION


ROOT = Path(__file__).resolve().parents[1]
TEST_WORKFLOW = ROOT / ".github/workflows/publish-testpypi.yml"
PYPI_WORKFLOW = ROOT / ".github/workflows/publish-pypi.yml"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def assert_no_long_lived_credentials(workflow: str) -> None:
    lowered = workflow.lower()
    for forbidden in ("password:", "username:", "secrets.", "api-token:", "skip-existing", "continue-on-error"):
        assert forbidden not in lowered


def test_testpypi_workflow_contract():
    workflow = read(TEST_WORKFLOW)
    assert "name: Publish to TestPyPI" in workflow
    assert "on:\n  workflow_dispatch:" in workflow
    assert "  push:" not in workflow
    assert "  pull_request:" not in workflow
    assert "  release:" not in workflow
    assert "name: testpypi" in workflow
    assert "repository-url: https://test.pypi.org/legacy/" in workflow
    assert "id-token: write" in workflow
    assert "needs: build" in workflow
    assert workflow.index("python -m pytest") < workflow.index("python -m build")
    assert "actions/upload-artifact@v7" in workflow
    assert "actions/download-artifact@v8" in workflow
    assert "pypa/gh-action-pypi-publish@release/v1" in workflow
    assert_no_long_lived_credentials(workflow)


def test_pypi_workflow_contract():
    workflow = read(PYPI_WORKFLOW)
    assert "name: Publish to PyPI" in workflow
    assert "on:\n  release:\n    types:\n      - published" in workflow
    assert "  push:" not in workflow
    assert "  pull_request:" not in workflow
    assert "workflow_dispatch" not in workflow
    assert "name: pypi" in workflow
    assert "test.pypi.org" not in workflow
    assert "id-token: write" in workflow
    assert "needs: build" in workflow
    assert "github.event.release.draft == false" in workflow
    assert "github.event.release.prerelease == false" in workflow
    assert "startsWith(github.event.release.tag_name, 'v')" in workflow
    assert "ref: ${{ github.event.release.tag_name }}" in workflow
    assert 'test "${RELEASE_TAG}" = "v${PACKAGE_VERSION}"' in workflow
    assert "pypa/gh-action-pypi-publish@release/v1" in workflow
    assert_no_long_lived_credentials(workflow)


def test_publish_jobs_have_oidc_but_build_jobs_do_not():
    for path in (TEST_WORKFLOW, PYPI_WORKFLOW):
        workflow = read(path)
        build, publish = workflow.split("  publish:\n", 1)
        assert "id-token: write" not in build
        assert "id-token: write" in publish
        assert "uses: actions/checkout" not in publish


def test_publishing_documentation_has_exact_trusted_publisher_values():
    document = read(ROOT / "docs/publishing.md")
    for expected in (
        "github-first-impression", "PiggyDoggo", "GitHub-First-Impression",
        "publish-testpypi.yml", "publish-pypi.yml", "`testpypi`", "`pypi`",
        "OpenID Connect", "future", "v0.2.0",
    ):
        assert expected in document
    assert "GitHub API token" in document
    assert "PyPI API token" in document


def test_readme_does_not_claim_pypi_install_is_available():
    readme = read(ROOT / "README.md")
    assert "Trusted Publishing has been verified on TestPyPI" in readme
    assert "The first production PyPI release is being prepared" in readme
    assert "pip install github-first-impression" not in readme
    assert "docs/publishing.md" in readme


def test_release_version_schema_and_changelog():
    assert __version__ == "0.2.2"
    assert SCHEMA_VERSION == "1.0"
    changelog = read(ROOT / "CHANGELOG.md")
    assert "## 0.2.2" in changelog
    assert "0.2.2 has been published" not in changelog


def test_workflows_use_supported_official_actions():
    allowed = {
        "actions/checkout@v7",
        "actions/setup-python@v7",
        "actions/upload-artifact@v7",
        "actions/download-artifact@v8",
        "pypa/gh-action-pypi-publish@release/v1",
    }
    old_actions = {
        "actions/checkout@v4",
        "actions/setup-python@v5",
        "actions/upload-artifact@v4",
        "actions/download-artifact@v4",
    }
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        actions = set(re.findall(r"uses:\s*([^\s]+)", read(path)))
        assert actions <= allowed
        assert actions.isdisjoint(old_actions)


def test_twine_is_development_only():
    metadata = tomllib.loads(read(ROOT / "pyproject.toml"))
    assert any(item.startswith("twine") for item in metadata["project"]["optional-dependencies"]["development"])
    assert "dependencies" not in metadata["project"]
