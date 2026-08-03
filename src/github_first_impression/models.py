from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class RepositoryData:
    owner: str
    name: str
    metadata: dict[str, Any]
    readme: str | None
    paths: list[str]
    has_release: bool
    has_tags: bool
    tree_truncated: bool = False


@dataclass
class Analysis:
    repository: RepositoryData
    checks: dict[str, bool]
    facts: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ScoreItem:
    key: str
    label: str
    points: int


@dataclass
class ScoreResult:
    total: int
    grade: str
    categories: dict[str, tuple[int, int]]
    awarded: dict[str, int]
