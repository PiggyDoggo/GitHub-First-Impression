# JSON output contract

GitHub First Impression schema `1.0` provides a stable JSON contract for coding agents and automation. Select it with `--format json`. The command writes exactly one JSON document to stdout. Human diagnostics and redacted debug tracebacks use stderr. See [Agent workflow examples](agent-examples.md) for Python, shell, and GitHub Actions integrations.

## Schema version

Every document contains:

```json
{
  "schema_version": "1.0"
}
```

`schema_version` describes this output contract independently from the tool version. Version 0.3.0 retains schema `1.0`: existing fields, stable check IDs, and their normal success shapes remain unchanged. A breaking output change requires a new `schema_version`. Consumers should ignore unknown fields.

## Successful analysis

A successful analysis contains these top-level fields:

| Field | Meaning |
| --- | --- |
| `schema_version` | JSON contract version, currently `1.0` |
| `tool` | Stable tool name and installed tool version |
| `repository` | Requested repository URL, owner, name, default branch, and archive status |
| `result` | Gate status, total score, grade, and configured threshold |
| `categories` | Category scores and every scored check |
| `blocking_issues` | Up to five high-value missing checks when a configured gate fails |
| `warnings` | Useful non-blocking observations |
| `artifacts` | Explicit Markdown report path, or `null` |
| `metadata` | Generation timestamp and API identity |

`result.status` is one of:

- `pass`: analysis completed and no threshold was configured, or the score met it;
- `fail`: analysis completed but the score was below `--fail-under`;
- `error`: input, API, network, serialization, or another tool operation failed.

The grade does not affect the exit code by itself. Without `--fail-under`, a successful analysis has status `pass` even if its grade is `Poor`.

## Categories and checks

Each category has a stable snake_case `id`, human-readable `label`, `score`, `max_score`, and `checks` array. Each check has:

| Field | Meaning |
| --- | --- |
| `id` | Stable snake_case rule identifier |
| `status` | `pass` or `fail` |
| `points` | Points actually awarded |
| `max_points` | Available points |
| `severity` | `info`, `warning`, or `error` prioritization hint |
| `message` | Short human-readable result |
| `suggested_fix` | Concrete remediation, or `null` when none is available |

Category and check IDs are independent from display wording. They are intended for agent workflows and remain stable within schema `1.0`.

## Issues and warnings

When a configured threshold fails, `blocking_issues` contains one to five of the highest-priority score deficits. Closely dependent README deficits are de-duplicated. A one-point gap therefore produces one issue rather than five. Each issue has a stable `id`, originating `check_id`, `severity`, `message`, `suggested_fix`, `points_lost`, `current_points`, and `max_points`.

These entries are prioritization hints, not absolute safety blockers and not a promise that fixing only the listed items will pass the gate.

`warnings` contains selected non-blocking signals such as missing README images or contribution guidance, or an unusually long README. Warning IDs are stable and unique within the list. `source` is `repository` for a repository presentation observation and `analysis` for a tool or API limitation. A warning tied to a scored rule has a valid `check_id`; metadata warnings may use `null`. Warnings never affect the exit code. These arrays are empty when there are no applicable items.

## Error documents

Errors still produce valid JSON and exit code `2`. An error document contains `schema_version`, `tool`, an error-valued `result`, `metadata`, and:

```json
{
  "error": {
    "code": "github_rate_limit",
    "message": "GitHub API rate limit exceeded.",
    "retryable": true,
    "details": {
      "reset_at": "2026-08-03T16:21:01+08:00"
    }
  }
}
```

Stable error codes currently include:

- `invalid_input`
- `invalid_threshold`
- `repository_not_found`
- `github_authentication_failed`
- `github_rate_limit`
- `github_network_error`
- `github_api_error`
- `github_response_invalid`
- `api_boundary_violation`
- `local_io_error`
- `unexpected_error`
- `json_serialization_error`

`retryable` indicates whether a later attempt may reasonably succeed; the tool itself does not automatically retry. `details` is an object and may contain structured context such as `reset_at`. It never contains request headers or tokens.

Scored repository-file evidence is internally present, absent, or unknown. Unknown evidence is a tool error rather than a failed check. This includes a required GitHub Contents response that is unavailable, malformed, contradictory, or exactly 1,000 entries without enough reliable positive evidence. In that path, `result.score` and `result.grade` are `null`; categories, remediation, and blocking issues are not generated, and `--fail-under` is not evaluated.

## Null values

JSON `null` means a value is not configured, not available, or not applicable. For example, `result.threshold` is `null` when `--fail-under` was not supplied, and `suggested_fix` may be `null` when the tool has no specific remediation. Empty strings are not used as missing values.

## Exit codes

| Code | Meaning |
| ---: | --- |
| `0` | Analysis completed and the quality gate passed |
| `1` | Analysis completed, but the score was below `--fail-under` |
| `2` | Tool, input, API, network, or serialization error |

Agents should parse the JSON for every exit code rather than treating all nonzero codes as the same failure.

## Markdown artifacts and stdout

JSON mode has no file side effect by default. `artifacts.markdown_report` is `null`, including when stdout is redirected to an audit file. Supplying `--output report.md` explicitly writes the report and records that path. `--output -` disables Markdown output in both JSON and text mode and never creates a file named `-`.

Text mode retains the original behavior: without `--output`, it writes `first-impression-report.md`.

JSON is encoded as UTF-8 and serialized with non-finite numbers disallowed. Field order is not part of the compatibility contract.

## Privacy boundary

JSON output does not contain GitHub tokens, request headers, README source text, repository source code, contributor profiles, or tracebacks. With `--debug`, a token-redacted traceback is written only to stderr.
