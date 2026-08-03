"""The complete, editable 100-point scoring policy lives in this module."""
from __future__ import annotations

from .models import Analysis, ScoreItem, ScoreResult


CATEGORY_IDS = {
    "Project description & positioning": "project_positioning",
    "README readability": "readme_readability",
    "Installation & usage": "installation_usage",
    "Project trust": "trust_signals",
    "Release & maintenance": "release_maintenance",
}

CHECK_IDS = {
    "description_present": "repository_description_present",
    "description_clear": "repository_description_clear",
    "topics": "repository_topics_present",
    "homepage": "repository_homepage_present",
    "readme": "readme_present",
    "readme_structure": "readme_has_heading_structure",
    "readme_adequate": "readme_has_adequate_length",
    "readme_code": "readme_has_code_block",
    "readme_image": "readme_has_image",
    "readme_links": "readme_has_links",
    "readme_license": "readme_has_license_guidance",
    "readme_contributing": "readme_has_contribution_guidance",
    "readme_install": "readme_has_installation_section",
    "install_command": "readme_has_copyable_install_command",
    "readme_usage": "readme_has_usage_section",
    "minimal_example": "readme_has_minimal_example",
    "license": "license_file_present",
    "contributing": "contributing_file_present",
    "tests": "tests_present",
    "workflows": "ci_workflow_present",
    "security": "security_policy_present",
    "code_of_conduct": "code_of_conduct_present",
    "issue_template": "issue_template_present",
    "pr_template": "pull_request_template_present",
    "changelog": "changelog_present",
    "docs": "docs_directory_present",
    "examples": "examples_directory_present",
    "release": "release_present",
    "tags": "version_tag_present",
    "recently_updated": "recent_push_activity",
    "not_archived": "repository_not_archived",
    "dependencies": "dependency_file_present",
    "build_config": "build_configuration_present",
}


SCORE_RULES: dict[str, tuple[ScoreItem, ...]] = {
    "Project description & positioning": (
        ScoreItem("description_present", "Repository has a description", 5),
        ScoreItem("description_clear", "Description is a useful length (20–160 characters)", 7),
        ScoreItem("topics", "Repository has topics", 5),
        ScoreItem("homepage", "Repository has a homepage", 3),
    ),
    "README readability": (
        ScoreItem("readme", "README exists", 4),
        ScoreItem("readme_structure", "README has an H1 and at least two H2 sections", 6),
        ScoreItem("readme_adequate", "README has at least 100 words", 3),
        ScoreItem("readme_code", "README contains a code block", 4),
        ScoreItem("readme_image", "README contains an image", 2),
        ScoreItem("readme_links", "README contains a link", 2),
        ScoreItem("readme_license", "README mentions the license", 2),
        ScoreItem("readme_contributing", "README mentions contributing", 2),
    ),
    "Installation & usage": (
        ScoreItem("readme_install", "README has installation/setup guidance", 6),
        ScoreItem("install_command", "README has a copyable install command", 6),
        ScoreItem("readme_usage", "README has usage/example guidance", 4),
        ScoreItem("minimal_example", "README has a minimal usage code example", 4),
    ),
    "Project trust": (
        ScoreItem("license", "License file exists", 4),
        ScoreItem("contributing", "Contributing guide exists", 2),
        ScoreItem("tests", "Test directory exists", 3),
        ScoreItem("workflows", "GitHub Actions workflow exists", 3),
        ScoreItem("security", "Security policy exists", 2),
        ScoreItem("code_of_conduct", "Code of conduct exists", 1),
        ScoreItem("issue_template", "Issue template exists", 1),
        ScoreItem("pr_template", "Pull request template exists", 1),
        ScoreItem("changelog", "Changelog exists", 1),
        ScoreItem("docs", "Documentation directory exists", 1),
        ScoreItem("examples", "Examples directory exists", 1),
    ),
    "Release & maintenance": (
        ScoreItem("release", "At least one GitHub Release exists", 4),
        ScoreItem("tags", "At least one version tag exists", 3),
        ScoreItem("recently_updated", "Code was pushed within the last two years", 3),
        ScoreItem("not_archived", "Repository is not archived", 2),
        ScoreItem("dependencies", "Dependency/lock file exists", 1),
        ScoreItem("build_config", "Build or packaging file exists", 2),
    ),
}

assert sum(item.points for rules in SCORE_RULES.values() for item in rules) == 100
assert set(CATEGORY_IDS) == set(SCORE_RULES)
assert {item.key for rules in SCORE_RULES.values() for item in rules} == set(CHECK_IDS)


def score(analysis: Analysis) -> ScoreResult:
    categories: dict[str, tuple[int, int]] = {}
    awarded: dict[str, int] = {}
    for category, rules in SCORE_RULES.items():
        earned = sum(rule.points for rule in rules if analysis.checks.get(rule.key, False))
        maximum = sum(rule.points for rule in rules)
        categories[category] = (earned, maximum)
        awarded.update({rule.key: rule.points if analysis.checks.get(rule.key, False) else 0 for rule in rules})
    total = sum(value[0] for value in categories.values())
    return ScoreResult(total, grade_for(total), categories, awarded)


def grade_for(total: int) -> str:
    if total >= 90:
        return "Excellent"
    if total >= 75:
        return "Good"
    if total >= 60:
        return "Fair"
    if total >= 40:
        return "Weak"
    return "Poor"
