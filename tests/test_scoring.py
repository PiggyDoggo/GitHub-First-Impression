from github_first_impression.models import Analysis, RepositoryData
from github_first_impression.scoring import SCORE_RULES, grade_for, score


def blank_repo():
    return RepositoryData("a", "b", {}, None, [], False, False)


def test_rules_total_exactly_100():
    assert sum(rule.points for rules in SCORE_RULES.values() for rule in rules) == 100


def test_all_checks_score_100():
    checks = {rule.key: True for rules in SCORE_RULES.values() for rule in rules}
    result = score(Analysis(blank_repo(), checks))
    assert result.total == 100
    assert result.grade == "Excellent"


def test_grades_at_boundaries():
    assert [(n, grade_for(n)) for n in (90, 75, 60, 40, 39)] == [
        (90, "Excellent"), (75, "Good"), (60, "Fair"), (40, "Weak"), (39, "Poor")
    ]

