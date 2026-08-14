# Changelog

## 0.3.0

### Changed

- Replace arbitrary-depth Git tree inspection with bounded default-branch Contents API evidence.
- Restrict license and community-file scoring to their documented root or GitHub-standard locations, exact candidate names, and direct ordinary files.
- Use at most eleven normal API requests per repository: five fixed requests and up to six conditional directory requests.
- Keep latest release and first tag as separate fixed requests.

### Reliability

- Treat incomplete, malformed, contradictory, or unavailable scored file evidence as a structured tool error instead of scoring it as absent.
- Treat a required 1,000-entry Contents response as incomplete for absence while preserving reliable positive evidence.
- Preserve per-check positive-evidence short circuiting and use complete parent listings to avoid speculative child-directory requests.
- Keep GitHub license metadata independent from the scored root license-file check.
- Continue through the remaining locked locations after a conditional directory failure so later positive evidence can resolve the affected check.
- Validate successful README, latest-release, and first-tag response shapes before using them for scoring.
- Reject contradictory Contents entry types and enforce the public-repository boundary immediately after metadata is received.
- Classify GitHub primary and secondary 403/429 rate-limit responses consistently without retrying them.
- Scope malformed Contents evidence to both the reported name and the validated direct-child path.
- Preserve authentication failures from conditional Contents requests as immediate global tool errors.
- Require an explicit exceeded/triggered signal before treating a 403 response body as rate limited.
- Limit conditional Contents error recovery to approved HTTP statuses while keeping status internal.
- Reject general-policy and negated rate-limit language as ordinary permission failures.
- Match only complete, approved rate-limit status sentences instead of accepted phrase prefixes.
- Reject non-integer internal HTTP statuses before conditional error localization.
- Parse `Retry-After` once as bounded ASCII seconds and ignore invalid values without changing 429 classification.
- Ignore invalid or out-of-range rate-limit reset timestamps without overriding established rate-limit errors.

### Compatibility

- Preserve JSON schema version 1.0, all existing check IDs and weights, the 100-point scale, and the 0/1/2 exit-code contract.
- Do not request the Community Profile API, read community-file bodies, or add externally consumable fields.

## 0.2.3

### Fixed

- Classify incomplete GitHub API responses as retryable `github_network_error` results instead of `unexpected_error`.
- Preserve structured JSON output and exit code `2` for interrupted network responses.

## 0.2.2

### Fixed

- Correctly classify GitHub network timeouts and connection failures as retryable `github_network_error` results instead of `unexpected_error`.

### Documentation

- Rewrite the README around coding-agent use cases.
- Add agent workflow examples for Codex, Claude Code, shell, Python, and GitHub Actions.
- Update publishing and JSON documentation for the production PyPI release.

### Compatibility

- Preserve JSON schema version 1.0.
- Preserve existing scoring, CLI, and exit-code behavior.

## 0.2.1

### Changed

- Updated official GitHub Actions used by CI and publishing workflows for current runner compatibility.

### Verified

- Published version 0.2.0 successfully to TestPyPI through OIDC Trusted Publishing.
- Installed version 0.2.0 from TestPyPI in a clean environment.
- Verified CLI startup, package metadata, structured JSON errors, and exit-code behavior.

## 0.2.0

### Added

- Stable JSON output for coding agents and automation
- Configurable quality threshold with `--fail-under`
- Distinct exit codes for pass, quality failure, and tool errors
- Stable category, check, issue, and error identifiers
- Structured JSON error responses
- Agent quality-gate documentation
- Side-effect-free JSON mode unless a Markdown output path is explicitly requested
- Structured argparse failures and warning source classification

## 0.1.0

Initial public release.

### Added

- Public repository analysis through GitHub's official REST API
- Deterministic 100-point scoring system
- README and repository structure checks
- Release and maintenance checks
- Markdown report generation
- Optional GitHub Token support
- Verbose score breakdown
- Responsible-use documentation
- Security and compliance tests
