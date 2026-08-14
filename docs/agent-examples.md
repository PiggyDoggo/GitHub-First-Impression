# Agent workflow examples

GitHub First Impression is designed to be the last deterministic check after an agent changes a public repository. It evaluates repository presentation signals, not the correctness of the code the agent wrote.

## Claude Code

Use the audit as the final loop before opening a pull request:

```text
Audit
  ↓
Fix the highest-priority repository-presentation issues
  ↓
Audit again
  ↓
Open the pull request only after the gate passes
```

Example instruction for Claude Code:

```text
After completing the requested changes, run:

github-first-impression \
  https://github.com/OWNER/REPOSITORY \
  --format json \
  --fail-under 80 \
  > audit.json

If the command exits with 1, inspect blocking_issues and failed checks, make
appropriate repository-presentation fixes, and run it again. Do not treat the
score as evidence of code correctness or security. Open the PR only after the
command exits with 0. If it exits with 2, report the tool error instead of
changing the repository to chase the score.
```

## Codex

Ask Codex to run the gate after development and before committing:

```text
Complete the implementation and its normal tests. Then run
github-first-impression against this public repository with --format json and
--fail-under 80. If the exit code is 1, address applicable blocking_issues and
run the audit again until it exits with 0. If it exits with 2, diagnose the tool
or input error. Commit only after the gate passes. Do not change product code
solely to increase this repository-presentation score.
```

The loop is:

1. Complete the requested development work and tests.
2. Run `github-first-impression`.
3. On exit `1`, review stable check IDs and make applicable fixes.
4. Repeat until exit `0` before committing.
5. On exit `2`, handle the tool error separately; it is not a quality-gate failure.

An exit `2` can also mean that scored GitHub Contents evidence was unavailable or incomplete. Do not interpret that result as a missing repository file, do not apply remediation from a previous run, and do not evaluate the configured score threshold.

## GitHub Actions

Run the gate before merging a pull request and again before a release. A minimal job can install the published CLI and audit the current public repository:

```yaml
name: Repository quality gate

on:
  pull_request:
  workflow_dispatch:

permissions:
  contents: read

jobs:
  quality-gate:
    runs-on: ubuntu-latest
    steps:
      - name: Install GitHub First Impression
        run: python -m pip install github-first-impression

      - name: Quality Gate
        run: |
          github-first-impression \
            https://github.com/${{ github.repository }} \
            --format json \
            --fail-under 80
```

The command uses the public GitHub REST API. `GITHUB_TOKEN` is optional; if supplied for rate-limit headroom, give it only the read access required for public repository metadata.

## CI policy

Recommended checkpoints:

- **Before a PR:** catch missing usage guidance, release signals, and repository metadata while the agent is still working.
- **Before a release:** confirm that packaging, documentation, trust, and release signals still satisfy the chosen threshold.

Choose a threshold that reflects the repository's own policy. Do not use the score to rank unrelated projects or as a substitute for code, security, dependency, or legal review.

## Parsing JSON

Parse by key, never by field position or serialized order. Consumers must ignore unknown fields so additive schema changes do not break agents. Use stable IDs such as `readme_has_usage_section` for automation; use human-readable messages only for display.

### Python

```python
import json
import subprocess

command = [
    "github-first-impression",
    "https://github.com/OWNER/REPOSITORY",
    "--format", "json",
    "--fail-under", "80",
]
completed = subprocess.run(command, capture_output=True, text=True)
document = json.loads(completed.stdout)

status = document["result"]["status"]
issue_ids = [issue["id"] for issue in document.get("blocking_issues", [])]

if completed.returncode == 0:
    print("gate passed")
elif completed.returncode == 1:
    print("gate failed:", issue_ids)
else:
    error = document.get("error", {})
    print("tool error:", error.get("code", "unknown_error"))
```

### Shell

```bash
set +e
github-first-impression \
  https://github.com/OWNER/REPOSITORY \
  --format json \
  --fail-under 80 \
  > audit.json
exit_code=$?
set -e

status=$(jq -r '.result.status' audit.json)
printf 'exit=%s status=%s\n' "$exit_code" "$status"

if [ "$exit_code" -eq 1 ]; then
  jq -r '.blocking_issues[]?.id' audit.json
elif [ "$exit_code" -eq 2 ]; then
  jq -r '.error.code' audit.json
fi
```

### GitHub Actions

This step preserves JSON for later steps even when the gate fails:

```yaml
- name: Run quality gate
  id: audit
  continue-on-error: true
  run: |
    github-first-impression \
      "https://github.com/${{ github.repository }}" \
      --format json \
      --fail-under 80 \
      > audit.json

- name: Read structured result
  if: always()
  run: |
    python - <<'PY'
    import json
    from pathlib import Path

    document = json.loads(Path("audit.json").read_text(encoding="utf-8"))
    print("status:", document["result"]["status"])
    print("blocking issue IDs:", [
        issue["id"] for issue in document.get("blocking_issues", [])
    ])
    PY

- name: Enforce quality gate
  if: steps.audit.outcome == 'failure'
  run: exit 1
```

The final enforcement step prevents `continue-on-error` from making the workflow pass. For more detail, see the [JSON output contract](json-output.md).
