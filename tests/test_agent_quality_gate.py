import http.client
import json
import os
import ssl
import subprocess
import sys
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest

from github_first_impression import __version__
from github_first_impression.analyzer import analyze
from github_first_impression.cli import main
from github_first_impression.errors import GitHubError
from github_first_impression.models import RepositoryData
from github_first_impression.scoring import CATEGORY_IDS, CHECK_IDS, SCORE_RULES, score
from github_first_impression.serialization import success_document


def repository() -> RepositoryData:
    readme = """# Widget

## Installation
```bash
pip install widget
```
## Usage
```python
import widget
```
[Documentation](https://example.test)
""" + (" useful" * 110)
    return RepositoryData(
        "acme", "widget",
        {
            "html_url": "https://github.com/acme/widget",
            "full_name": "acme/widget",
            "description": "A useful public widget for deterministic testing",
            "topics": ["widget"], "homepage": None, "default_branch": "main",
            "language": "Python", "archived": False, "pushed_at": "2026-08-01T00:00:00Z",
        },
        readme,
        ["LICENSE", "tests/test_widget.py", ".github/workflows/test.yml", "pyproject.toml"],
        False, False,
    )


def invoke(capsys, tmp_path, *extra, raised=None):
    output = tmp_path / "report.md"
    effect = raised if raised is not None else repository()
    with patch("github_first_impression.cli.GitHubClient.fetch_repository", side_effect=effect if isinstance(effect, Exception) else None, return_value=None if isinstance(effect, Exception) else effect):
        code = main(["https://github.com/acme/widget", "--output", str(output), *extra])
    captured = capsys.readouterr()
    return code, captured, output


def test_json_success_is_machine_readable_and_private(capsys, tmp_path):
    code, captured, output = invoke(capsys, tmp_path, "--format", "json")
    document = json.loads(captured.out)
    assert code == 0
    assert captured.err == ""
    assert document["schema_version"] == "1.0"
    assert document["tool"] == {"name": "github-first-impression", "version": __version__}
    assert document["repository"]["url"] == "https://github.com/acme/widget"
    assert document["artifacts"]["markdown_report"] == str(output)
    assert output.is_file()
    assert sum(item["score"] for item in document["categories"]) == document["result"]["score"]
    assert all(category["id"] and category["checks"] for category in document["categories"])
    encoded = captured.out
    assert "Authorization" not in encoded
    assert "pip install widget" not in encoded
    assert "Traceback" not in encoded


def test_json_default_has_no_markdown_side_effect(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with patch("github_first_impression.cli.GitHubClient.fetch_repository", return_value=repository()), patch("github_first_impression.cli.Path.write_text") as write_mock:
        code = main(["https://github.com/acme/widget", "--format", "json"])
    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert code == 0
    assert captured.err == ""
    assert document["artifacts"]["markdown_report"] is None
    write_mock.assert_not_called()
    assert not (tmp_path / "first-impression-report.md").exists()


def test_output_dash_disables_markdown_in_both_formats(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for output_format in ("json", "text"):
        with patch("github_first_impression.cli.GitHubClient.fetch_repository", return_value=repository()):
            code = main(["https://github.com/acme/widget", "--format", output_format, "--output", "-"])
        captured = capsys.readouterr()
        assert code == 0
        if output_format == "json":
            assert json.loads(captured.out)["artifacts"]["markdown_report"] is None
        assert not (tmp_path / "-").exists()
        assert not (tmp_path / "first-impression-report.md").exists()


def test_threshold_equal_above_below_and_absent(capsys, tmp_path):
    actual = score(analyze(repository())).total
    for threshold, expected in ((actual, 0), (actual - 1, 0), (actual + 1, 1)):
        code, captured, _ = invoke(capsys, tmp_path, "--format", "json", "--fail-under", str(threshold))
        document = json.loads(captured.out)
        assert code == expected
        assert document["result"]["threshold"] == threshold
        assert document["result"]["status"] == ("fail" if expected else "pass")
    code, captured, _ = invoke(capsys, tmp_path, "--format", "json")
    assert code == 0
    assert json.loads(captured.out)["result"]["threshold"] is None


@pytest.mark.parametrize("value", ["-1", "101", "not-an-integer"])
def test_invalid_threshold_is_json_tool_error(capsys, tmp_path, value):
    code, captured, _ = invoke(capsys, tmp_path, "--format", "json", "--fail-under", value)
    document = json.loads(captured.out)
    assert code == 2
    assert document["result"]["status"] == "error"
    assert document["error"]["code"] == "invalid_threshold"


def test_invalid_url_is_structured_json(capsys, tmp_path):
    code = main(["https://example.com/acme/widget", "--format", "json", "--output", str(tmp_path / "report.md")])
    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert code == 2
    assert document["error"]["code"] == "invalid_input"


@pytest.mark.parametrize("error, expected_code, retryable", [
    (GitHubError("repository_not_found", "Repository not found."), "repository_not_found", False),
    (GitHubError("github_authentication_failed", "GitHub rejected the token."), "github_authentication_failed", False),
    (GitHubError("github_rate_limit", "GitHub API rate limit exceeded.", True, {"reset_at": "2026-08-03T16:21:01+08:00"}), "github_rate_limit", True),
    (GitHubError("github_network_error", "Could not connect to GitHub.", True), "github_network_error", True),
])
def test_api_errors_are_structured(capsys, tmp_path, error, expected_code, retryable):
    code, captured, output = invoke(capsys, tmp_path, "--format", "json", "--fail-under", "75", raised=error)
    document = json.loads(captured.out)
    assert code == 2
    assert not output.exists()
    assert document["error"]["code"] == expected_code
    assert document["error"]["retryable"] is retryable
    assert document["result"]["threshold"] == 75
    assert "Traceback" not in captured.out
    assert document["metadata"]["generated_at"]


def test_debug_traceback_stays_on_stderr_and_redacts_token(capsys, tmp_path):
    secret = "secret-token-for-debug"
    error = RuntimeError(secret)
    code, captured, _ = invoke(capsys, tmp_path, "--format", "json", "--debug", "--token", secret, raised=error)
    document = json.loads(captured.out)
    assert code == 2
    assert document["error"]["code"] == "unexpected_error"
    assert document["error"]["retryable"] is False
    assert "Traceback" not in captured.out
    assert secret not in captured.out + captured.err
    assert "[REDACTED]" in captured.err


class TimeoutResponse:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self, *args, **kwargs):
        raise TimeoutError("The read operation timed out")


def test_response_read_timeout_is_retryable_network_error(monkeypatch, capsys, tmp_path):
    secret = "timeout-test-token"
    monkeypatch.setenv("GITHUB_TOKEN", secret)
    monkeypatch.chdir(tmp_path)
    with patch("urllib.request.urlopen", return_value=TimeoutResponse()):
        code = main([
            "https://github.com/langflow-ai/langflow",
            "--format", "json", "--output", "-", "--debug",
        ])
    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert code == 2
    assert document["error"]["code"] == "github_network_error"
    assert document["error"]["retryable"] is True
    assert document["error"]["code"] != "unexpected_error"
    assert "Could not connect to GitHub" in captured.err
    assert "Traceback" in captured.err
    assert secret not in captured.out + captured.err
    assert not (tmp_path / "-").exists()
    assert not (tmp_path / "first-impression-report.md").exists()


class IncompleteReadResponse:
    def __init__(self):
        self.read_count = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self, *args, **kwargs):
        self.read_count += 1
        partial = b"partial" + b"-response-content"
        raise http.client.IncompleteRead(partial, 67717)


def test_incomplete_read_is_retryable_network_error_without_retry(monkeypatch, capsys, tmp_path):
    secret = "incomplete-read-test-token"
    response = IncompleteReadResponse()
    monkeypatch.setenv("GITHUB_TOKEN", secret)
    monkeypatch.chdir(tmp_path)
    with patch("urllib.request.urlopen", return_value=response) as urlopen:
        code = main([
            "https://github.com/langflow-ai/langflow",
            "--format", "json", "--output", "-", "--debug",
        ])
    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert code == 2
    assert document["error"]["code"] == "github_network_error"
    assert document["error"]["retryable"] is True
    assert document["error"]["code"] != "unexpected_error"
    assert "GitHub returned an incomplete response while reading repository data." in captured.err
    assert "Traceback" not in captured.out
    assert "Traceback" in captured.err
    assert "partial-response-content" not in captured.out + captured.err
    assert secret not in captured.out + captured.err
    assert response.read_count == 1
    assert urlopen.call_count == 1
    assert not (tmp_path / "-").exists()
    assert not (tmp_path / "first-impression-report.md").exists()


@pytest.mark.parametrize("network_error", [
    http.client.RemoteDisconnected("remote closed the connection"),
    ConnectionResetError("connection reset"),
    ConnectionAbortedError("connection aborted"),
    BrokenPipeError("broken pipe"),
    ssl.SSLError("TLS transport failed"),
])
def test_standard_library_transport_errors_are_retryable_network_errors(capsys, network_error):
    with patch("urllib.request.urlopen", side_effect=network_error):
        code = main(["https://github.com/acme/widget", "--format", "json", "--output", "-"])
    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert code == 2
    assert document["error"]["code"] == "github_network_error"
    assert document["error"]["retryable"] is True


def test_url_error_remains_retryable_network_error(capsys):
    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
        code = main(["https://github.com/acme/widget", "--format", "json", "--output", "-"])
    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert code == 2
    assert document["error"]["code"] == "github_network_error"
    assert document["error"]["retryable"] is True


def test_text_mode_and_verbose_remain_compatible(capsys, tmp_path):
    code, captured, output = invoke(capsys, tmp_path, "--verbose")
    assert code == 0
    assert "GITHUB FIRST IMPRESSION" in captured.out
    assert "Full score breakdown:" in captured.out
    assert output.is_file()


def test_text_default_still_creates_markdown(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with patch("github_first_impression.cli.GitHubClient.fetch_repository", return_value=repository()):
        code = main(["https://github.com/acme/widget"])
    captured = capsys.readouterr()
    assert code == 0
    assert "Markdown report written to first-impression-report.md" in captured.out
    assert (tmp_path / "first-impression-report.md").is_file()


def test_archived_repository_without_threshold_still_exits_0(capsys):
    archived = repository()
    archived.metadata["archived"] = True
    with patch("github_first_impression.cli.GitHubClient.fetch_repository", return_value=archived):
        code = main(["https://github.com/acme/widget", "--format", "json"])
    document = json.loads(capsys.readouterr().out)
    assert document["repository"]["archived"] is True
    assert document["result"]["status"] == "pass"
    assert code == 0


def test_markdown_write_failure_is_json_exit_2(capsys, tmp_path):
    with patch("github_first_impression.cli.GitHubClient.fetch_repository", return_value=repository()), patch("github_first_impression.cli.Path.write_text", side_effect=OSError("read only")):
        code = main(["https://github.com/acme/widget", "--format", "json", "--output", str(tmp_path / "report.md")])
    captured = capsys.readouterr()
    assert code == 2
    assert json.loads(captured.out)["error"]["code"] == "local_io_error"


def test_json_serialization_failure_has_one_fallback_document(capsys):
    with patch("github_first_impression.cli.GitHubClient.fetch_repository", return_value=repository()), patch("github_first_impression.cli.json.dumps", side_effect=TypeError("cannot serialize")):
        code = main(["https://github.com/acme/widget", "--format", "json"])
    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert code == 2
    assert document["error"]["code"] == "json_serialization_error"
    assert document["metadata"]["generated_at"]


@pytest.mark.parametrize("argv, expected_code", [
    (["https://github.com/acme/widget", "--format", "yaml"], "invalid_input"),
    (["--format", "json"], "invalid_input"),
])
def test_argparse_errors_are_json_on_stdout(capsys, argv, expected_code):
    with pytest.raises(SystemExit) as caught:
        main(argv)
    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert caught.value.code == 2
    assert document["error"]["code"] == expected_code
    assert captured.out.startswith("{") and captured.out.endswith("}\n")
    assert "usage:" not in captured.out
    assert "usage:" in captured.err


def test_stable_ids_and_generated_issue_ids_are_unique():
    assert len(CATEGORY_IDS.values()) == len(set(CATEGORY_IDS.values()))
    assert len(CHECK_IDS.values()) == len(set(CHECK_IDS.values()))
    analysis = analyze(repository())
    result = score(analysis)
    document = success_document(analysis, result, threshold=100, report_path="report.md")
    check_ids = [check["id"] for category in document["categories"] for check in category["checks"]]
    assert len(check_ids) == len(set(check_ids))
    for field in ("blocking_issues", "warnings"):
        ids = [issue["id"] for issue in document[field]]
        assert len(ids) == len(set(ids))
    assert 1 <= len(document["blocking_issues"]) <= 5
    valid_check_ids = set(check_ids)
    assert all(issue["check_id"] in valid_check_ids for issue in document["blocking_issues"])
    assert all(warning["check_id"] is None or warning["check_id"] in valid_check_ids for warning in document["warnings"])
    assert all(warning["source"] in {"repository", "analysis"} for warning in document["warnings"])

    analysis.checks["tree_truncated"] = True
    tree_document = success_document(analysis, result, threshold=None, report_path=None)
    tree_warning = next(item for item in tree_document["warnings"] if item["id"] == "github_tree_truncated")
    assert tree_warning["source"] == "analysis"
    assert tree_warning["check_id"] is None


def test_one_point_deficit_produces_one_blocking_issue():
    analysis = analyze(repository())
    checks = {rule.key: True for rules in SCORE_RULES.values() for rule in rules}
    one_point_rule = next(rule for rules in SCORE_RULES.values() for rule in rules if rule.points == 1)
    checks[one_point_rule.key] = False
    analysis.checks.update(checks)
    result = score(analysis)
    document = success_document(analysis, result, threshold=100, report_path=None)
    assert len(document["blocking_issues"]) == 1
    issue = document["blocking_issues"][0]
    assert issue["points_lost"] == 1
    assert issue["current_points"] == 0
    assert issue["max_points"] == 1


def test_zero_score_below_one_exits_1_and_warnings_do_not_change_exit(capsys, tmp_path):
    analysis = analyze(repository())
    analysis.checks.update({rule.key: False for rules in SCORE_RULES.values() for rule in rules})
    with patch("github_first_impression.cli.GitHubClient.fetch_repository", return_value=repository()), patch("github_first_impression.cli.analyze", return_value=analysis):
        code = main(["https://github.com/acme/widget", "--format", "json", "--fail-under", "1"])
    document = json.loads(capsys.readouterr().out)
    assert document["result"]["score"] == 0
    assert document["warnings"]
    assert code == 1


def test_real_module_entry_point_agent_workflow_is_offline(tmp_path):
    root = Path(__file__).resolve().parents[1]
    hook = tmp_path / "sitecustomize.py"
    hook.write_text(
        "from github_first_impression.github_client import GitHubClient\n"
        "from github_first_impression.models import RepositoryData\n"
        "def fixed(self, owner, name):\n"
        "    return RepositoryData(owner, name, {'html_url': f'https://github.com/{owner}/{name}', 'description': 'A deterministic fixture repository description', 'default_branch': 'main', 'archived': False}, '# Fixture', [], False, False)\n"
        "GitHubClient.fetch_repository = fixed\n",
        encoding="utf-8",
    )
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join((str(tmp_path), str(root / "src")))
    command = [sys.executable, "-m", "github_first_impression", "https://github.com/acme/widget", "--format", "json", "--fail-under", "100"]
    completed = subprocess.run(command, cwd=tmp_path, env=environment, text=True, capture_output=True, check=False)
    document = json.loads(completed.stdout)
    assert completed.returncode == 1
    assert completed.stderr == ""
    assert document["result"]["status"] == "fail"
    assert document["blocking_issues"]
    assert document["artifacts"]["markdown_report"] is None
    assert not (tmp_path / "first-impression-report.md").exists()
