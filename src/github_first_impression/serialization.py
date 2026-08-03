from __future__ import annotations

from datetime import datetime
from typing import Any

from . import __version__
from .errors import ToolError
from .models import Analysis, ScoreResult
from .report import SUGGESTIONS
from .scoring import CATEGORY_IDS, CHECK_IDS, SCORE_RULES

SCHEMA_VERSION = "1.0"
TOOL_NAME = "github-first-impression"


def success_document(
    analysis: Analysis,
    result: ScoreResult,
    *,
    threshold: int | None,
    report_path: str | None,
) -> dict[str, Any]:
    gate_failed = threshold is not None and result.total < threshold
    categories = []
    missing_checks: list[tuple[int, int, dict[str, Any]]] = []
    order = 0
    for label, rules in SCORE_RULES.items():
        earned, maximum = result.categories[label]
        checks = []
        for rule in rules:
            passed = analysis.checks.get(rule.key, False)
            check_id = CHECK_IDS[rule.key]
            severity = "error" if rule.points >= 4 else "warning" if rule.points >= 2 else "info"
            suggested_fix = None if passed else SUGGESTIONS.get(rule.key)
            check = {
                "id": check_id,
                "status": "pass" if passed else "fail",
                "points": rule.points if passed else 0,
                "max_points": rule.points,
                "severity": severity,
                "message": f"{rule.label}." if passed else f"Missing: {rule.label}.",
                "suggested_fix": suggested_fix,
            }
            checks.append(check)
            if not passed:
                missing_checks.append((rule.points, order, check))
            order += 1
        categories.append({
            "id": CATEGORY_IDS[label],
            "label": _category_label(label),
            "score": earned,
            "max_score": maximum,
            "checks": checks,
        })

    blocking_issues = []
    if gate_failed:
        candidates = _deduplicate_blocking_candidates(analysis, missing_checks)
        for _, _, check in sorted(candidates, key=lambda item: (-item[0], item[1]))[:5]:
            blocking_issues.append({
                "id": f"missing_{check['id']}",
                "check_id": check["id"],
                "severity": "error",
                "message": check["message"],
                "suggested_fix": check["suggested_fix"],
                "points_lost": check["max_points"] - check["points"],
                "current_points": check["points"],
                "max_points": check["max_points"],
            })

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": {"name": TOOL_NAME, "version": __version__},
        "repository": _repository(analysis),
        "result": {
            "status": "fail" if gate_failed else "pass",
            "score": result.total,
            "grade": result.grade,
            "threshold": threshold,
        },
        "categories": categories,
        "blocking_issues": blocking_issues,
        "warnings": _warnings(analysis),
        "artifacts": {"markdown_report": report_path},
        "metadata": {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "api": "GitHub REST API",
        },
    }


def error_document(error: ToolError, *, threshold: int | None) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": {"name": TOOL_NAME, "version": __version__},
        "result": {"status": "error", "score": None, "grade": None, "threshold": threshold},
        "error": {
            "code": error.code,
            "message": error.message.splitlines()[0],
            "retryable": error.retryable,
            "details": error.details,
        },
        "metadata": {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "api": "GitHub REST API",
        },
    }


def _repository(analysis: Analysis) -> dict[str, Any]:
    repo = analysis.repository
    metadata = repo.metadata
    return {
        "url": metadata.get("html_url") or f"https://github.com/{repo.owner}/{repo.name}",
        "owner": repo.owner,
        "name": repo.name,
        "default_branch": metadata.get("default_branch"),
        "archived": bool(metadata.get("archived")),
    }


def _category_label(label: str) -> str:
    return {
        "Project description & positioning": "Project description and positioning",
        "Installation & usage": "Installation and usage",
        "Project trust": "Trust signals",
        "Release & maintenance": "Release and maintenance",
    }.get(label, label)


def _warnings(analysis: Analysis) -> list[dict[str, Any]]:
    warnings = []
    candidates = (
        ("readme_image", "readme_image_missing", "README does not contain an image or screenshot.", "Add a screenshot when a visual preview would help new visitors."),
        ("readme_contributing", "readme_contribution_guidance_missing", "README does not mention contribution guidance.", "Link to contribution guidance from the README."),
    )
    for check_key, issue_id, message, suggested_fix in candidates:
        if not analysis.checks.get(check_key):
            warnings.append({"id": issue_id, "check_id": CHECK_IDS[check_key], "severity": "warning", "source": "repository", "message": message, "suggested_fix": suggested_fix})
    if analysis.checks.get("readme_too_long"):
        warnings.append({"id": "readme_unusually_long", "check_id": None, "severity": "warning", "source": "repository", "message": "README is unusually long and may be harder to scan.", "suggested_fix": "Move deep reference material into dedicated documentation."})
    if analysis.checks.get("tree_truncated"):
        warnings.append({"id": "github_tree_truncated", "check_id": None, "severity": "warning", "source": "analysis", "message": "GitHub truncated the recursive file tree; some file checks may be incomplete.", "suggested_fix": None})
    return warnings


def _deduplicate_blocking_candidates(
    analysis: Analysis,
    missing_checks: list[tuple[int, int, dict[str, Any]]],
) -> list[tuple[int, int, dict[str, Any]]]:
    if not analysis.checks.get("readme"):
        readme_ids = {CHECK_IDS[key] for key in CHECK_IDS if key.startswith("readme_") or key in {"install_command", "minimal_example"}}
        return [item for item in missing_checks if item[2]["id"] not in readme_ids or item[2]["id"] == CHECK_IDS["readme"]]
    suppressed = set()
    if not analysis.checks.get("install_command") and not analysis.checks.get("readme_install"):
        suppressed.add(CHECK_IDS["readme_install"])
    if not analysis.checks.get("minimal_example") and not analysis.checks.get("readme_usage"):
        suppressed.add(CHECK_IDS["readme_usage"])
    return [item for item in missing_checks if item[2]["id"] not in suppressed]
