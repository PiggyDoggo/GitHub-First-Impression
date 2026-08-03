# GitHub First Impression

Analyze the first impression of a public GitHub repository using the official GitHub REST API and transparent, deterministic rules. The tool produces a local score, practical recommendations, and a Markdown report without AI.

## Features

- Scores a public repository from 0 to 100
- Reports repository metadata, README signals, trust files, packaging, releases, and maintenance status
- Explains every awarded and missing point in a complete checklist
- Prioritizes specific improvements
- Prints a terminal report and writes `first-impression-report.md`
- Requires no GitHub login, database, AI API, or runtime dependency outside Python's standard library

## Requirements

- Python 3.12 or newer
- Network access to `api.github.com`
- Ubuntu, macOS, or another environment that can run Python 3.12

## Installation

Clone the repository and install it in an isolated environment:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install .
```

For development and tests, install pytest as well:

```bash
python -m pip install pytest
```

## Usage

Run from a source checkout:

```bash
PYTHONPATH=src python -m github_first_impression https://github.com/owner/repository
```

After installation, either interface works:

```bash
python -m github_first_impression https://github.com/owner/repository
github-first-impression https://github.com/owner/repository
```

Choose another report location with `--output PATH`. Use `--debug` only when detailed exception output is useful.

### Optional GitHub token

Using `GITHUB_TOKEN` is optional. A token increases the API rate limit but is not used to bypass GitHub's restrictions. Prefer the environment variable so the token does not enter shell history:

```bash
export GITHUB_TOKEN="your_token"
github-first-impression https://github.com/pallets/flask
```

The command-line option is also supported, but is less private because shell history and process-listing tools may expose arguments:

```bash
github-first-impression https://github.com/pallets/flask --token "your_token"
```

Use a token with no permissions beyond reading public repository information. The program sends it only in the HTTPS `Authorization` header and never stores it, includes it in a URL, or writes it to a report. It does not rotate tokens. See [Responsible Use](RESPONSIBLE_USE.md#token-safety).

Use `--verbose` to display every awarded and missing score item in the terminal. Markdown reports always contain the complete score breakdown.

## Example output

```text
OVERALL SCORE
-------------

Overall Score: 78/100
Grade: Good

CATEGORY SCORES
---------------
- Project description & positioning: 18/20
- README readability: 20/25
- Installation & usage: 17/20
- Project trust: 13/20
- Release & maintenance: 10/15

Markdown report written to first-impression-report.md
```

Scores above are illustrative; actual results depend on the repository at audit time.

## Scoring

The five categories are:

| Category | Points |
| --- | ---: |
| Project description & positioning | 20 |
| README readability | 25 |
| Installation & usage | 20 |
| Project trust | 20 |
| Release & maintenance | 15 |

Grades are Excellent (90–100), Good (75–89), Fair (60–74), Weak (40–59), and Poor (0–39). The full policy—including every check and point value—is in `src/github_first_impression/scoring.py`. Results contain no random component.

## What is checked

The audit checks the repository description, topics, homepage, language, activity, and archive status. It examines README structure and keyword-based installation, usage, license, contribution, links, images, and code examples. It also detects common community files, tests, workflows, documentation, examples, dependency manifests, package/build files, GitHub Releases, and tags. Filename comparisons are case-insensitive.

## Running tests

```bash
python -m pytest
```

## Responsible Use

This tool analyzes public GitHub repositories through GitHub's official REST API. It does not access or parse GitHub web pages, bypass access controls, evade API rate limits, access private repositories, or automatically enumerate repositories.

Each analysis is initiated by the user for one specific public repository, and the report is generated locally. Repository content remains subject to its original license and copyright terms. Users are responsible for complying with GitHub's Terms of Service and applicable laws. See [RESPONSIBLE_USE.md](RESPONSIBLE_USE.md) for the complete usage boundaries.

## Known limitations

- Unauthenticated GitHub API requests are rate-limited (typically more strictly than authenticated requests).
- The client stops on a rate-limit response and does not retry, change identity, or fall back to HTML access.
- Private repositories are intentionally unsupported.
- README checks use headings, regular expressions, and keywords; they do not understand prose semantically.
- A recursively fetched Git tree can be truncated by GitHub for extremely large repositories, so some files may be missed.
- “Recently updated” means a code push within two years; this is a broad signal, not a guarantee of active maintenance.
- GitHub's open issue count can include open pull requests.

## License

[MIT](LICENSE)
