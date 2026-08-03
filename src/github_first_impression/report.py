from __future__ import annotations

from datetime import datetime
from .models import Analysis, ScoreResult
from .scoring import SCORE_RULES


CHECK_LABELS = {
    "description_present": "Description exists", "description_clear": "Description has a clear length",
    "topics": "Topics configured", "homepage": "Homepage configured", "readme": "README exists",
    "readme_h1": "README level-one heading", "readme_install": "Installation instructions",
    "readme_structure": "README heading structure",
    "readme_usage": "Usage instructions", "readme_code": "README code block", "readme_image": "README image",
    "readme_license": "README license section", "readme_contributing": "README contributing section",
    "readme_links": "README links", "readme_adequate": "README suitable length",
    "readme_too_short": "README is too short", "readme_too_long": "README may be too long",
    "license": "LICENSE", "contributing": "CONTRIBUTING", "changelog": "CHANGELOG",
    "code_of_conduct": "CODE_OF_CONDUCT", "security": "SECURITY", "workflows": "GitHub Actions workflows",
    "issue_template": "Issue template", "pr_template": "Pull request template", "docs": "docs directory",
    "examples": "examples directory", "tests": "test directory", "dependencies": "dependency/lock file",
    "build_config": "build/package file", "package_config": "language package configuration",
    "release": "GitHub Release", "tags": "version tag", "install_command": "copyable install command",
    "minimal_example": "minimal usage example", "recently_updated": "updated in the last two years",
    "not_archived": "repository is active (not archived)",
}

SUGGESTIONS = {
    "description_present": "Add a concise repository description that says what the project does and who it is for.",
    "description_clear": "Rewrite the repository description as a clear 20–160 character value proposition.",
    "topics": "Add relevant GitHub topics so visitors can classify and discover the project quickly.",
    "readme": "Add a README with a project overview, installation steps, and a minimal usage example.",
    "readme_h1": "Start the README with one level-one heading containing the project name.",
    "readme_structure": "Organize the README with one project title and at least two clear level-two sections.",
    "readme_adequate": "Aim for a focused README of roughly 100–3,000 words; cover the essentials and move deep detail to docs.",
    "readme_install": "Add an “Installation” section with prerequisites and the shortest supported setup path.",
    "install_command": "Include at least one installation command that readers can copy and run directly.",
    "readme_usage": "Add a “Usage” or “Quick start” section showing the first useful action.",
    "minimal_example": "Put a minimal, runnable example in a fenced code block under the usage section.",
    "license": "Add a LICENSE file so visitors immediately know how they may use the project.",
    "tests": "Add a tests directory with core behavior tests and explain how to run them.",
    "workflows": "Add a small GitHub Actions workflow that runs the test suite on pull requests.",
    "contributing": "Add CONTRIBUTING.md with local setup, test, and pull request instructions.",
    "release": "Publish a GitHub Release with a version number and concise release notes.",
    "tags": "Create version tags so users can identify stable snapshots.",
    "security": "Add SECURITY.md describing supported versions and how to report vulnerabilities privately.",
    "changelog": "Add a CHANGELOG that summarizes user-visible changes by version.",
    "package_config": "Add the standard package manifest for the project's language to make installation predictable.",
    "recently_updated": "Clarify maintenance status or publish a maintenance update; no code push was seen in two years.",
    "not_archived": "The repository is archived; point visitors to a maintained successor or explain its read-only status.",
}

PRIORITY = list(SUGGESTIONS)


def _metadata_lines(analysis: Analysis) -> list[str]:
    m = analysis.repository.metadata
    updated = m.get("pushed_at") or m.get("updated_at") or "Unknown"
    return [
        f"- Repository: {m.get('full_name', analysis.repository.owner + '/' + analysis.repository.name)}",
        f"- Description: {m.get('description') or 'Not set'}",
        f"- Topics: {', '.join(m.get('topics') or []) or 'None'}",
        f"- Homepage: {m.get('homepage') or 'Not set'}",
        f"- Default branch: {m.get('default_branch') or 'Unknown'}",
        f"- Primary language: {m.get('language') or 'Unknown'}",
        f"- Stars / Forks / Open issues: {m.get('stargazers_count', 0)} / {m.get('forks_count', 0)} / {m.get('open_issues_count', 0)}",
        f"- Last code update: {updated}",
        f"- Archived: {'Yes' if m.get('archived') else 'No'}",
        f"- README size: {analysis.facts['readme_words']} words, {analysis.facts['readme_lines']} lines",
    ]


def render_markdown(analysis: Analysis, result: ScoreResult) -> str:
    all_rules = [rule for rules in SCORE_RULES.values() for rule in rules]
    strengths = [rule.label for rule in all_rules if analysis.checks.get(rule.key)]
    missing = [rule for rule in all_rules if not analysis.checks.get(rule.key)]
    biggest = sorted(missing, key=lambda r: (-r.points, all_rules.index(r)))[:5]
    suggestions = [(key, SUGGESTIONS[key]) for key in PRIORITY if not analysis.checks.get(key)][:8]

    lines = [
        "# GitHub First Impression Report", "", "## Repository information", "", *_metadata_lines(analysis), "",
        "## Overall score", "", f"**Overall Score: {result.total}/100**", f"**Grade: {result.grade}**", "",
        "## Category scores", "",
    ]
    for name, (earned, maximum) in result.categories.items():
        lines += [f"### {name}: {earned}/{maximum}", ""]
        for rule in SCORE_RULES[name]:
            if analysis.checks.get(rule.key):
                lines.append(f"- +{rule.points} {rule.label}")
            else:
                lines.append(f"- +0 {rule.label} (missing; {rule.points} points available)")
        lines.append("")
    lines += ["", "## What makes a good impression", ""]
    lines.extend(f"- {item}" for item in strengths[:10]) if strengths else lines.append("- No positive signals were detected yet.")
    lines += ["", "## Biggest first-impression issues", ""]
    lines.extend(f"- Missing: {item.label} (worth {item.points} points)" for item in biggest) if biggest else lines.append("- No scored issues detected.")
    lines += ["", "## Prioritized recommendations", ""]
    lines.extend(f"{index}. {message}" for index, (_, message) in enumerate(suggestions, 1)) if suggestions else lines.append("1. Keep the visible documentation and release information current.")
    lines += ["", "## Complete checklist", ""]
    for category, rules in SCORE_RULES.items():
        lines += [f"### {category}", ""]
        lines.extend(f"- [{'x' if analysis.checks.get(rule.key) else ' '}] {rule.label} (+{rule.points})" for rule in rules)
        lines.append("")
    lines += ["### Additional observed signals", ""]
    scored_keys = {r.key for r in all_rules}
    lines.extend(f"- [{'x' if value else ' '}] {CHECK_LABELS.get(key, key)}" for key, value in analysis.checks.items() if key not in scored_keys)
    lines += ["", f"_Generated at {datetime.now().astimezone().isoformat(timespec='seconds')}. Scoring is deterministic and rule-based._", ""]
    return "\n".join(lines)


def render_terminal(analysis: Analysis, result: ScoreResult, *, verbose: bool = False) -> str:
    m = analysis.repository.metadata
    output = [
        "GITHUB FIRST IMPRESSION", "=======================",
        f"Repository: {m.get('full_name', analysis.repository.owner + '/' + analysis.repository.name)}",
        f"Overall Score: {result.total}/100", f"Grade: {result.grade}", "", "Category scores:",
    ]
    output.extend(f"- {name}: {earned}/{maximum}" for name, (earned, maximum) in result.categories.items())
    if verbose:
        output += ["", "Full score breakdown:"]
        for category, rules in SCORE_RULES.items():
            earned, maximum = result.categories[category]
            output += ["", f"{category}: {earned}/{maximum}"]
            for rule in rules:
                awarded = result.awarded[rule.key]
                suffix = "" if awarded else f" (missing; {rule.points} available)"
                output.append(f"  +{awarded} {rule.label}{suffix}")
    else:
        output += ["", "Run with --verbose to see the full score breakdown."]
    return "\n".join(output)
