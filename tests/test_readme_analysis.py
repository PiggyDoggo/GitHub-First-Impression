from github_first_impression.analyzer import analyze
from github_first_impression.evidence import SCORED_FILE_KEYS
from github_first_impression.models import EvidenceState, RepositoryData


def make_repo(readme):
    return RepositoryData("acme", "widget", {"description": "A useful widget for testing projects", "topics": [], "archived": False}, readme, [], False, False)


def test_detects_readme_features():
    text = """# Widget

## Installation
```bash
pip install widget
```
## Usage
```python
import widget
```
[Documentation](https://example.com)
## License
MIT License
## Contributing
Welcome.
""" + (" useful" * 100)
    result = analyze(make_repo(text))
    for key in ("readme", "readme_h1", "readme_install", "install_command", "readme_usage", "minimal_example", "readme_links", "readme_license", "readme_contributing"):
        assert result.checks[key], key


def test_short_readme_is_flagged():
    result = analyze(make_repo("# Tiny\nHello"))
    assert result.checks["readme_too_short"]
    assert not result.checks["readme_adequate"]


def test_empty_repository_is_analyzable():
    result = analyze(RepositoryData("acme", "empty", {"archived": False}, None, [], False, False))
    assert result.facts["readme_words"] == 0
    assert not result.checks["readme"]


def test_analyzer_uses_collected_file_evidence():
    repo = make_repo(None)
    repo.file_evidence = {key: EvidenceState.ABSENT for key in SCORED_FILE_KEYS}
    repo.file_evidence["license"] = EvidenceState.PRESENT
    repo.file_evidence["code_of_conduct"] = EvidenceState.PRESENT
    result = analyze(repo)
    assert result.checks["license"]
    assert not result.checks["security"]
    assert result.checks["code_of_conduct"]


def test_negative_statements_do_not_count_as_guidance():
    text = """# Project

## Installation
No installation is required.
## Usage
This project has no usage examples yet.
## License
License information will be added later.
## Contributing
Contributions are currently not accepted.
```text
placeholder
```
"""
    result = analyze(make_repo(text))
    for key in ("readme_install", "install_command", "readme_usage", "minimal_example", "readme_license", "readme_contributing"):
        assert not result.checks[key], key
