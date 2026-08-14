import http.client
import io
import json
import urllib.error
from datetime import datetime, timezone
from email.message import Message
from unittest.mock import patch

import pytest

import github_first_impression.cli as cli
import github_first_impression.github_client as github_client
from github_first_impression.analyzer import analyze
from github_first_impression.errors import GitHubError
from github_first_impression.github_client import API_ORIGIN, GitHubClient, _NOT_FOUND
from github_first_impression.models import RepositoryData
from github_first_impression.report import render_markdown
from github_first_impression.scoring import score


class JsonResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class ExplodingHeaderValue:
    def __str__(self):
        raise AssertionError("an untrusted header value was stringified")


class ExplodingStringHeader(str):
    def strip(self, *args, **kwargs):
        raise AssertionError("a str subclass reached header parsing")


def test_github_error_has_one_canonical_runtime_identity():
    assert github_client.GitHubError is GitHubError
    error = GitHubError("github_network_error", "offline", True, {"phase": "read"})
    assert error.code == "github_network_error"
    assert error.message == "offline"
    assert error.retryable is True
    assert error.details == {"phase": "read"}
    assert error._http_status is None


def response(payload):
    return JsonResponse(json.dumps(payload).encode())


def http_error(code, headers=None, payload=None):
    body = None if payload is None else io.BytesIO(json.dumps(payload).encode())
    return urllib.error.HTTPError(
        f"{API_ORIGIN}/repos/acme/widget",
        code,
        "failure",
        http.client.HTTPMessage() if headers is None else headers,
        body,
    )


def test_cli_token_takes_priority_over_environment(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "environment-secret")
    assert cli.resolve_token("command-secret") == "command-secret"


def test_environment_token_enters_authorization_header(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "environment-secret")
    with patch("urllib.request.urlopen", return_value=response({})) as mocked:
        GitHubClient(token=cli.resolve_token(None))._get("/repos/acme/widget")
    request = mocked.call_args.args[0]
    assert request.get_header("Authorization") == "Bearer environment-secret"
    assert "environment-secret" not in request.full_url


def test_anonymous_request_has_no_authorization_and_uses_only_api_host():
    with patch("urllib.request.urlopen", return_value=response({})) as mocked:
        GitHubClient()._get("/repos/acme/widget")
    request = mocked.call_args.args[0]
    assert request.get_header("Authorization") is None
    assert request.full_url.startswith(f"{API_ORIGIN}/")
    assert "github.com/" not in request.full_url.removeprefix(API_ORIGIN)


def test_rate_limit_stops_repository_requests_and_shows_local_time():
    headers = Message()
    headers["X-RateLimit-Remaining"] = "0"
    headers["X-RateLimit-Reset"] = "1785741625"
    headers["Retry-After"] = "60"
    with patch("urllib.request.urlopen", side_effect=http_error(403, headers)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient().fetch_repository("acme", "widget")
    assert mocked.call_count == 1
    message = str(caught.value)
    assert "2026-08-03" in message
    assert "Retry-After: 60" in message
    assert "stopped making requests" in message


@pytest.mark.parametrize("status, headers, payload", [
    (429, Message(), None),
    (403, Message(), {"message": "You have exceeded a secondary rate limit."}),
])
def test_primary_and_secondary_rate_limits_are_classified_without_retry(status, headers, payload):
    if status == 429:
        headers["X-RateLimit-Remaining"] = "0"
    else:
        headers["Retry-After"] = "60"
    with patch("urllib.request.urlopen", side_effect=http_error(status, headers, payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_rate_limit"
    assert caught.value.retryable is True
    assert mocked.call_count == 1


def test_secondary_rate_limit_official_message_is_classified_without_headers():
    payload = {"message": "You have exceeded a secondary rate limit."}
    with patch("urllib.request.urlopen", side_effect=http_error(403, payload=payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_rate_limit"
    assert caught.value.retryable is True
    assert mocked.call_count == 1


@pytest.mark.parametrize("message", [
    "API rate limit exceeded.",
    "API rate limit has been exceeded!",
    "API rate limit exceeded for 192.0.2.1.",
    "Secondary rate limit exceeded.",
    "SECONDARY RATE LIMIT HAS BEEN TRIGGERED!",
    "You have exceeded a secondary rate limit.",
    "The caller has triggered an API rate limit!",
    "You have triggered an abuse detection mechanism.",
    "This request triggered a secondary rate limit.",
    "THIS REQUEST HAS TRIGGERED AN API RATE LIMIT.",
    "  You   have exceeded a secondary rate limit.\n",
])
def test_official_rate_limit_exceeded_or_triggered_messages_are_classified(message):
    payload = {"message": message}
    with patch("urllib.request.urlopen", side_effect=http_error(403, payload=payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_rate_limit"
    assert caught.value.retryable is True
    assert mocked.call_count == 1


@pytest.mark.parametrize("status", [403, 429])
@pytest.mark.parametrize("raw, expected", [
    ("0", 0),
    ("1", 1),
    ("60", 60),
    ("120", 120),
    ("00060", 60),
    (" 120 ", 120),
    ("\t120\t", 120),
    ("9007199254740991", 9007199254740991),
])
def test_valid_retry_after_is_a_bounded_secondary_rate_limit_signal(status, raw, expected):
    headers = Message()
    headers["rEtRy-AfTeR"] = raw
    payload = {"message": "Resource not accessible by integration"}
    with patch("urllib.request.urlopen", side_effect=http_error(status, headers, payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_rate_limit"
    assert caught.value.retryable is True
    assert caught.value._http_status == status
    assert caught.value.details == {"retry_after_seconds": expected}
    assert f"Retry-After: {expected} seconds" in caught.value.message
    assert mocked.call_count == 1


@pytest.mark.parametrize("retry_after", ["60", "²"])
def test_rate_limit_signals_do_not_reclassify_http_401(retry_after):
    headers = Message()
    headers["X-RateLimit-Remaining"] = "0"
    headers["Retry-After"] = retry_after
    payload = {"message": "You have exceeded a secondary rate limit."}
    with patch("urllib.request.urlopen", side_effect=http_error(401, headers, payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_authentication_failed"
    assert caught.value.retryable is False
    assert caught.value._http_status == 401
    assert caught.value.details == {}
    assert mocked.call_count == 1


@pytest.mark.parametrize("payload", [
    {"message": "All API requests are subject to an API rate limit, but this resource is forbidden."},
    {"message": "Requests are subject to rate limits described in the documentation."},
    {"message": "API users may be subject to a secondary rate limit."},
    {"message": "The documentation explains when requests are subject to a secondary rate limit."},
    {"message": "No rate limit was exceeded. Permission denied."},
    {"message": "No API rate limit has been exceeded. Permission denied."},
    {"message": "The caller has not exceeded the rate limit."},
    {"message": "This request did not trigger a secondary rate limit."},
    {"message": "This request is not subject to a secondary rate limit."},
    {"message": "The secondary rate limit was not triggered."},
    {"message": "Access forbidden; this endpoint documents a rate limit for callers."},
    {"message": "Permission denied. See the rate limit documentation."},
    {"message": "This API has a rate limit, but access is forbidden for this resource."},
    {"message": "Resource not accessible by integration"},
    {"message": "limit"},
    {"message": "secondary"},
    {},
    {"message": None},
    {"message": True},
    {"message": 123},
    {"message": []},
    {"message": {}},
])
def test_permission_or_incidental_rate_words_are_not_rate_limits(payload):
    with patch("urllib.request.urlopen", side_effect=http_error(403, payload=payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_api_error"
    assert caught.value.retryable is False
    assert mocked.call_count == 1


@pytest.mark.parametrize("message", [
    "API rate limit exceeded errors are described in the documentation; permission denied.",
    "API rate limit exceeded? No. This resource is forbidden.",
    "API rate limit exceeded is an example response phrase, not the status of this request.",
    "API rate limit triggered messages may occur in the future.",
    "Secondary rate limit exceeded is a documentation heading; access is forbidden.",
    "API rate limit exceeded\nis quoted here only as documentation.",
    "You have exceeded a secondary rate limit is the example text in the manual, not this result.",
    "API rate limit exceeded — documentation example only.",
    "API rate limit exceeded: this is a quoted heading.",
    "API rate limit exceeded; however, that phrase does not describe this request.",
    "API rate limit exceeded (example response).",
    "API rate limit exceeded if the quota is exhausted.",
    "API rate limit exceeded messages can appear under heavy load.",
    "API rate limit exceeded was the error returned by a different request.",
    "API rate limit exceeded is not the current status.",
    "Secondary rate limit triggered? No.",
    "You have exceeded a secondary rate limit — quoted from the documentation.",
    "The caller has triggered abuse detection is merely an example.",
    "This request triggered a secondary rate limit would be the expected message.",
    "API   RATE LIMIT EXCEEDED — DOCUMENTATION EXAMPLE ONLY.",
    "API rate limit exceeded;\nthat was another request, not this one.",
    "API rate limit exceeded     (example response).",
    "'API rate limit exceeded' is a quoted heading.",
    "\"You have exceeded a secondary rate limit\" is documentation text.",
])
def test_complete_rate_limit_phrases_reject_trailing_explanations(message):
    payload = {"message": message}
    with patch("urllib.request.urlopen", side_effect=http_error(403, payload=payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_api_error"
    assert caught.value.retryable is False
    assert caught.value._http_status == 403
    assert mocked.call_count == 1


def test_permission_403_is_not_misclassified_as_rate_limit():
    payload = {"message": "Resource not accessible by integration"}
    with patch("urllib.request.urlopen", side_effect=http_error(403, payload=payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_api_error"
    assert caught.value.retryable is False
    assert mocked.call_count == 1


def test_malformed_rate_limit_headers_do_not_crash_or_retry():
    headers = Message()
    headers["Retry-After"] = "later"
    headers["X-RateLimit-Reset"] = "not-a-timestamp"
    with patch("urllib.request.urlopen", side_effect=http_error(429, headers)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_rate_limit"
    assert caught.value.details == {}
    assert "Retry-After:" not in caught.value.message
    assert mocked.call_count == 1


_OUT_OF_RANGE_RESET = "9" * 100


@pytest.mark.parametrize(
    "status,retry_after,remaining,payload,expected_code,expected_retry_after",
    [
        pytest.param(429, "60", None, None, "github_rate_limit", 60, id="429-valid-retry"),
        pytest.param(429, "²", None, None, "github_rate_limit", None, id="429-invalid-retry"),
        pytest.param(403, "60", None, None, "github_rate_limit", 60, id="403-valid-retry"),
        pytest.param(403, "²", "0", None, "github_rate_limit", None, id="403-remaining"),
        pytest.param(
            403,
            "²",
            None,
            {"message": "You have exceeded a secondary rate limit."},
            "github_rate_limit",
            None,
            id="403-message",
        ),
        pytest.param(
            403,
            None,
            None,
            {"message": "Resource not accessible by integration"},
            "github_api_error",
            None,
            id="403-reset-only",
        ),
    ],
)
def test_out_of_range_reset_cannot_override_rate_limit_classification(
    status,
    retry_after,
    remaining,
    payload,
    expected_code,
    expected_retry_after,
):
    headers = http.client.HTTPMessage()
    headers["X-RateLimit-Reset"] = _OUT_OF_RANGE_RESET
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    if remaining is not None:
        headers["X-RateLimit-Remaining"] = remaining
    with patch("urllib.request.urlopen", side_effect=http_error(status, headers, payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert isinstance(headers, http.client.HTTPMessage)
    assert caught.value.code == expected_code
    assert caught.value.retryable is (expected_code == "github_rate_limit")
    assert caught.value._http_status == status
    expected_details = (
        {"retry_after_seconds": expected_retry_after}
        if expected_retry_after is not None
        else {}
    )
    assert caught.value.details == expected_details
    assert "reset_at" not in caught.value.details
    assert _OUT_OF_RANGE_RESET not in caught.value.message
    if expected_code == "github_rate_limit":
        assert "expected to reset at:\nUnknown" in caught.value.message
        if expected_retry_after is None:
            assert "Retry-After:" not in caught.value.message
        else:
            assert f"Retry-After: {expected_retry_after} seconds" in caught.value.message
    assert mocked.call_count == 1


@pytest.mark.parametrize("status", [403, 429])
@pytest.mark.parametrize(
    "reset",
    [
        pytest.param("", id="empty"),
        pytest.param(" ", id="sp-only"),
        pytest.param("\t", id="htab-only"),
        pytest.param("²", id="superscript"),
        pytest.param("１２３", id="fullwidth"),
        pytest.param("١٢٣", id="arabic-indic"),
        pytest.param("１２3", id="mixed-unicode"),
        pytest.param("+1", id="plus"),
        pytest.param("-1", id="minus"),
        pytest.param("1.0", id="decimal"),
        pytest.param("1e9", id="exponent"),
        pytest.param("1_000", id="underscore"),
        pytest.param("0x10", id="hex"),
        pytest.param("1 2", id="embedded-space"),
        pytest.param("12seconds", id="suffix"),
        pytest.param(_OUT_OF_RANGE_RESET, id="100-digits"),
        pytest.param("9" * 4300, id="4300-digits"),
        pytest.param("9" * 4301, id="4301-digits"),
        pytest.param("9" * 16, id="length-boundary-out-of-platform-range"),
        pytest.param("9" * 17, id="length-boundary-plus-one"),
        pytest.param("00000001785741625", id="17-digit-leading-zero"),
        pytest.param("1\n", id="lf"),
        pytest.param("\r1", id="cr"),
        pytest.param("1\r\n", id="crlf"),
        pytest.param("1\x00", id="nul"),
        pytest.param("\x071", id="bel"),
        pytest.param("1\x1f", id="unit-separator"),
        pytest.param("1\x7f", id="del"),
        pytest.param("\v1", id="vertical-tab"),
        pytest.param("\f1", id="form-feed"),
        pytest.param("\u00a01\u00a0", id="nbsp"),
        pytest.param("\u20031\u2003", id="em-space"),
    ],
)
def test_untrusted_reset_strings_are_ignored_without_losing_other_evidence(status, reset):
    headers = http.client.HTTPMessage()
    headers["X-RateLimit-Reset"] = reset
    headers["Retry-After"] = "60"
    if status == 403:
        headers["X-RateLimit-Remaining"] = "0"
    with patch("urllib.request.urlopen", side_effect=http_error(status, headers)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert isinstance(headers, http.client.HTTPMessage)
    assert caught.value.code == "github_rate_limit"
    assert caught.value.retryable is True
    assert caught.value._http_status == status
    assert caught.value.details == {"retry_after_seconds": 60}
    assert "expected to reset at:\nUnknown" in caught.value.message
    assert "Retry-After: 60 seconds" in caught.value.message
    assert mocked.call_count == 1


@pytest.mark.parametrize("status", [403, 429])
@pytest.mark.parametrize(
    "reset",
    [
        None,
        True,
        1,
        1.0,
        b"1",
        ["1"],
        {"epoch": 1},
        object(),
        ExplodingHeaderValue(),
        ExplodingStringHeader("1785741625"),
    ],
)
def test_non_string_reset_values_fail_closed(status, reset):
    headers = http.client.HTTPMessage()
    headers["X-RateLimit-Reset"] = reset
    headers["Retry-After"] = "60"
    if status == 403:
        headers["X-RateLimit-Remaining"] = "0"
    with patch("urllib.request.urlopen", side_effect=http_error(status, headers)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_rate_limit"
    assert caught.value.retryable is True
    assert caught.value._http_status == status
    assert caught.value.details == {"retry_after_seconds": 60}
    assert "expected to reset at:\nUnknown" in caught.value.message
    assert mocked.call_count == 1


@pytest.mark.parametrize("status", [403, 429])
@pytest.mark.parametrize(
    "raw, epoch",
    [
        ("0", 0),
        ("1", 1),
        ("1785741625", 1785741625),
        ("1893456000", 1893456000),
        (" \t1785741625\t ", 1785741625),
        ("0000001785741625", 1785741625),
    ],
)
def test_valid_reset_preserves_existing_format_and_retry_after(status, raw, epoch):
    headers = http.client.HTTPMessage()
    headers["x-RaTeLiMiT-rEsEt"] = raw
    headers["Retry-After"] = "60"
    with patch("urllib.request.urlopen", side_effect=http_error(status, headers)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_rate_limit"
    assert caught.value.retryable is True
    assert caught.value._http_status == status
    assert caught.value.details["retry_after_seconds"] == 60
    reset_at = caught.value.details["reset_at"]
    parsed = datetime.fromisoformat(reset_at)
    assert parsed.tzinfo is not None
    assert parsed.astimezone(timezone.utc) == datetime.fromtimestamp(epoch, timezone.utc)
    assert reset_at.replace("T", " ", 1) in caught.value.message
    assert "Retry-After: 60 seconds" in caught.value.message
    assert mocked.call_count == 1


@pytest.mark.parametrize("status", [403, 429])
def test_valid_reset_survives_malformed_retry_after(status):
    headers = http.client.HTTPMessage()
    headers["X-RateLimit-Reset"] = "1785741625"
    headers["Retry-After"] = "²"
    if status == 403:
        headers["X-RateLimit-Remaining"] = "0"
    with patch("urllib.request.urlopen", side_effect=http_error(status, headers)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_rate_limit"
    assert caught.value.retryable is True
    assert caught.value._http_status == status
    assert set(caught.value.details) == {"reset_at"}
    assert "Retry-After:" not in caught.value.message
    assert mocked.call_count == 1


@pytest.mark.parametrize("reset", ["1785741625", "²", _OUT_OF_RANGE_RESET])
def test_reset_values_do_not_reclassify_http_401(reset):
    headers = http.client.HTTPMessage()
    headers["X-RateLimit-Reset"] = reset
    headers["X-RateLimit-Remaining"] = "0"
    headers["Retry-After"] = "60"
    payload = {"message": "You have exceeded a secondary rate limit."}
    with patch("urllib.request.urlopen", side_effect=http_error(401, headers, payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_authentication_failed"
    assert caught.value.retryable is False
    assert caught.value._http_status == 401
    assert caught.value.details == {}
    assert mocked.call_count == 1


@pytest.mark.parametrize("reset", ["1785741625", "²", _OUT_OF_RANGE_RESET])
def test_reset_alone_is_not_403_rate_limit_evidence(reset):
    headers = http.client.HTTPMessage()
    headers["X-RateLimit-Reset"] = reset
    payload = {"message": "Resource not accessible by integration"}
    with patch("urllib.request.urlopen", side_effect=http_error(403, headers, payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_api_error"
    assert caught.value.retryable is False
    assert caught.value._http_status == 403
    assert caught.value.details == {}
    assert mocked.call_count == 1


@pytest.mark.parametrize(
    "platform_error",
    [
        ValueError("invalid timestamp"),
        TypeError("invalid timestamp type"),
        OSError("platform timestamp failure"),
        OverflowError("timestamp out of range"),
    ],
)
def test_reset_platform_failures_cannot_override_rate_limit(platform_error):
    headers = http.client.HTTPMessage()
    headers["X-RateLimit-Reset"] = "1785741625"
    headers["Retry-After"] = "60"
    with (
        patch("github_first_impression.github_client.datetime") as mocked_datetime,
        patch("urllib.request.urlopen", side_effect=http_error(429, headers)) as mocked,
    ):
        mocked_datetime.fromtimestamp.side_effect = platform_error
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_rate_limit"
    assert caught.value.retryable is True
    assert caught.value._http_status == 429
    assert caught.value.details == {"retry_after_seconds": 60}
    assert "expected to reset at:\nUnknown" in caught.value.message
    assert mocked.call_count == 1


@pytest.mark.parametrize("retry_after, expected_details", [
    ("60", {"retry_after_seconds": 60}),
    ("²", {}),
])
def test_out_of_range_reset_keeps_429_public_error_contract(
    retry_after, expected_details, capsys,
):
    headers = http.client.HTTPMessage()
    headers["X-RateLimit-Reset"] = _OUT_OF_RANGE_RESET
    headers["Retry-After"] = retry_after
    with patch("urllib.request.urlopen", side_effect=http_error(429, headers)) as mocked:
        code = cli.main([
            "https://github.com/acme/widget", "--format", "json", "--fail-under", "100",
        ])
    document = json.loads(capsys.readouterr().out)
    assert code == 2
    assert document["error"] == {
        "code": "github_rate_limit",
        "message": "GitHub API rate limit exceeded.",
        "retryable": True,
        "details": expected_details,
    }
    assert document["result"]["score"] is None
    assert document["result"]["grade"] is None
    assert "http_status" not in json.dumps(document)
    assert mocked.call_count == 1


def test_valid_reset_and_retry_after_keep_429_public_error_details(capsys):
    epoch = 1785741625
    headers = http.client.HTTPMessage()
    headers["X-RateLimit-Reset"] = str(epoch)
    headers["Retry-After"] = "60"
    with patch("urllib.request.urlopen", side_effect=http_error(429, headers)) as mocked:
        code = cli.main([
            "https://github.com/acme/widget", "--format", "json", "--fail-under", "100",
        ])
    document = json.loads(capsys.readouterr().out)
    assert code == 2
    assert document["error"]["code"] == "github_rate_limit"
    assert document["error"]["message"] == "GitHub API rate limit exceeded."
    assert document["error"]["retryable"] is True
    assert document["error"]["details"]["retry_after_seconds"] == 60
    reset_at = datetime.fromisoformat(document["error"]["details"]["reset_at"])
    assert reset_at.astimezone(timezone.utc) == datetime.fromtimestamp(epoch, timezone.utc)
    assert "http_status" not in json.dumps(document)
    assert mocked.call_count == 1


def test_malformed_403_rate_headers_do_not_create_a_false_rate_limit():
    headers = Message()
    headers["Retry-After"] = "later"
    headers["X-RateLimit-Remaining"] = "not-a-number"
    payload = {"message": "Permission denied. See the rate limit documentation."}
    with patch("urllib.request.urlopen", side_effect=http_error(403, headers, payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_api_error"
    assert caught.value.retryable is False
    assert mocked.call_count == 1


@pytest.mark.parametrize("status", [403, 429])
@pytest.mark.parametrize("retry_after", [
    "²",
    "１２３",
    "١٢٣",
    "一",
    "1²",
    "１２3",
    "+120",
    "-1",
    "1.0",
    "1e3",
    "1_000",
    "0x10",
    "1 2",
    "12seconds",
    "",
    " ",
    "\t\t",
    "9007199254740992",
    "10000000000000000",
    "9" * 4301,
    "1\t2",
    "120\n",
    "\r120",
    "6\x000",
    "\v120",
    "\f120",
    "\u00a0120\u00a0",
    "Wed, 21 Oct 2015 07:28:00 GMT",
])
def test_untrusted_retry_after_strings_fail_closed(status, retry_after):
    headers = Message()
    headers["Retry-After"] = retry_after
    payload = {"message": "Resource not accessible by integration"}
    with patch("urllib.request.urlopen", side_effect=http_error(status, headers, payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    expected_code = "github_api_error" if status == 403 else "github_rate_limit"
    assert caught.value.code == expected_code
    assert caught.value.retryable is (status == 429)
    assert caught.value._http_status == status
    assert caught.value.details == {}
    assert "Retry-After:" not in caught.value.message
    assert mocked.call_count == 1


@pytest.mark.parametrize("status", [403, 429])
@pytest.mark.parametrize("retry_after", [
    None,
    True,
    120,
    120.0,
    b"120",
    ["120"],
    {"seconds": 120},
    ExplodingHeaderValue(),
    ExplodingStringHeader("120"),
])
def test_non_string_retry_after_values_fail_closed(status, retry_after):
    headers = {"Retry-After": retry_after}
    payload = {"message": "Resource not accessible by integration"}
    with patch("urllib.request.urlopen", side_effect=http_error(status, headers, payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    expected_code = "github_api_error" if status == 403 else "github_rate_limit"
    assert caught.value.code == expected_code
    assert caught.value.retryable is (status == 429)
    assert caught.value._http_status == status
    assert caught.value.details == {}
    assert "Retry-After:" not in caught.value.message
    assert mocked.call_count == 1


@pytest.mark.parametrize("status", [403, 429])
def test_latin1_superscript_retry_after_from_real_header_parser_fails_closed(status):
    headers = http.client.parse_headers(io.BytesIO(b"Retry-After: \xb2\r\n\r\n"))
    assert headers["Retry-After"] == "²"
    payload = {"message": "Resource not accessible by integration"}
    with patch("urllib.request.urlopen", side_effect=http_error(status, headers, payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    expected_code = "github_api_error" if status == 403 else "github_rate_limit"
    assert caught.value.code == expected_code
    assert caught.value.retryable is (status == 429)
    assert caught.value._http_status == status
    assert caught.value.details == {}
    assert mocked.call_count == 1


@pytest.mark.parametrize("signal", ["remaining", "message"])
def test_invalid_retry_after_does_not_override_other_reliable_403_signals(signal):
    headers = Message()
    headers["Retry-After"] = "²"
    payload = {"message": "Resource not accessible by integration"}
    if signal == "remaining":
        headers["X-RateLimit-Remaining"] = "0"
    else:
        payload = {"message": "You have exceeded a secondary rate limit."}
    with patch("urllib.request.urlopen", side_effect=http_error(403, headers, payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_rate_limit"
    assert caught.value.retryable is True
    assert caught.value._http_status == 403
    assert caught.value.details == {}
    assert "Retry-After:" not in caught.value.message
    assert mocked.call_count == 1


def test_all_malformed_403_signals_remain_a_permission_error():
    headers = Message()
    headers["Retry-After"] = "²"
    headers["X-RateLimit-Remaining"] = "not-a-number"
    payload = {"message": ["You have exceeded a secondary rate limit."]}
    with patch("urllib.request.urlopen", side_effect=http_error(403, headers, payload)) as mocked:
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget")
    assert caught.value.code == "github_api_error"
    assert caught.value.retryable is False
    assert caught.value._http_status == 403
    assert caught.value.details == {}
    assert mocked.call_count == 1


@pytest.mark.parametrize("retry_after", ["²", "9" * 4301])
def test_malformed_retry_after_keeps_429_public_error_contract(retry_after, capsys):
    headers = Message()
    headers["Retry-After"] = retry_after
    with patch("urllib.request.urlopen", side_effect=http_error(429, headers)) as mocked:
        code = cli.main([
            "https://github.com/acme/widget", "--format", "json", "--fail-under", "100",
        ])
    document = json.loads(capsys.readouterr().out)
    assert code == 2
    assert document["error"]["code"] == "github_rate_limit"
    assert document["error"]["retryable"] is True
    assert document["error"]["details"] == {}
    assert "Retry-After:" not in document["error"]["message"]
    assert document["result"]["score"] is None
    assert document["result"]["grade"] is None
    assert mocked.call_count == 1


def test_429_is_structured_exit_two(capsys):
    with patch("urllib.request.urlopen", side_effect=http_error(429)) as mocked:
        code = cli.main([
            "https://github.com/acme/widget", "--format", "json", "--fail-under", "100",
        ])
    document = json.loads(capsys.readouterr().out)
    assert code == 2
    assert document["error"]["code"] == "github_rate_limit"
    assert document["error"]["retryable"] is True
    assert document["result"]["score"] is None
    assert document["result"]["grade"] is None
    assert mocked.call_count == 1


def test_404_stops_and_private_repository_has_friendly_error():
    with patch("urllib.request.urlopen", side_effect=http_error(404)) as mocked:
        with pytest.raises(GitHubError, match="private"):
            GitHubClient().fetch_repository("acme", "private")
    assert mocked.call_count == 1


def test_optional_404_has_a_distinct_absence_sentinel():
    with patch("urllib.request.urlopen", side_effect=http_error(404)):
        result = GitHubClient()._get("/repos/acme/widget/readme", optional=True)
    assert result is _NOT_FOUND


@pytest.mark.parametrize("status", [404, 409])
def test_contents_404_or_conflict_is_incomplete_evidence(status):
    with patch("urllib.request.urlopen", side_effect=http_error(status)):
        with pytest.raises(GitHubError) as caught:
            GitHubClient()._get("/repos/acme/widget/contents?ref=main", contents=True)
    assert caught.value.code == "github_response_invalid"
    assert "scoring was not performed" in caught.value.message


def test_token_is_redacted_from_normal_and_debug_errors(monkeypatch, capsys):
    secret = "super-secret-token"
    monkeypatch.setattr(cli, "run", lambda args: (_ for _ in ()).throw(RuntimeError(secret)))
    assert cli.main(["https://github.com/acme/widget", "--token", secret, "--debug"]) == 2
    captured = capsys.readouterr()
    assert secret not in captured.out + captured.err
    assert "[REDACTED]" in captured.err


def test_report_never_copies_readme_source_or_headers():
    secret = "local-token-that-must-not-appear"
    source = "print('complete source marker')"
    readme = f"# Widget\n\n## Usage\n```python\n{source}\n```\n" + secret + (" words" * 110)
    repo = RepositoryData(
        "acme", "widget",
        {"full_name": "acme/widget", "description": "A suitable public project description", "archived": False},
        readme, ["LICENSE"], False, False,
    )
    analysis = analyze(repo)
    report = render_markdown(analysis, score(analysis))
    assert secret not in report
    assert source not in report
    assert "Authorization" not in report
    assert "Traceback (most recent call last)" not in report


def test_markdown_breakdown_sums_to_categories():
    repo = RepositoryData("a", "b", {"archived": False}, "# B", [], False, False)
    analysis = analyze(repo)
    result = score(analysis)
    report = render_markdown(analysis, result)
    for category, (earned, maximum) in result.categories.items():
        assert f"### {category}: {earned}/{maximum}" in report
    assert result.total == sum(earned for earned, _ in result.categories.values())
