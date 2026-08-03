import pytest

from github_first_impression.cli import parse_github_url


@pytest.mark.parametrize("url, expected", [
    ("https://github.com/python/cpython", ("python", "cpython")),
    ("http://www.github.com/pallets/flask.git", ("pallets", "flask")),
])
def test_valid_urls(url, expected):
    assert parse_github_url(url) == expected


@pytest.mark.parametrize("url", [
    "not-a-url", "https://gitlab.com/a/b", "https://github.com.evil.test/a/b",
    "https://github.com@evil.test/a/b", "https://github.com/a", "https://github.com/a/b/issues",
    "https://github.com/a/b?token=secret", "https://github.com/a/b#readme",
])
def test_invalid_urls(url):
    with pytest.raises(ValueError):
        parse_github_url(url)
