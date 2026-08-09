from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    INVALID_INPUT = "invalid_input"
    INVALID_THRESHOLD = "invalid_threshold"
    INVALID_OUTPUT = "invalid_output"
    REPOSITORY_NOT_FOUND = "repository_not_found"
    GITHUB_AUTHENTICATION_FAILED = "github_authentication_failed"
    GITHUB_RATE_LIMIT = "github_rate_limit"
    GITHUB_NETWORK_ERROR = "github_network_error"
    GITHUB_API_ERROR = "github_api_error"
    GITHUB_RESPONSE_INVALID = "github_response_invalid"
    API_BOUNDARY_VIOLATION = "api_boundary_violation"
    LOCAL_IO_ERROR = "local_io_error"
    UNEXPECTED_ERROR = "unexpected_error"
    JSON_SERIALIZATION_ERROR = "json_serialization_error"


@dataclass
class ToolError(Exception):
    code: ErrorCode | str
    message: str
    retryable: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.message


@dataclass
class GitHubError(ToolError):
    """A normalized error from the official GitHub REST API boundary."""

    _http_status: int | None = field(
        default=None,
        repr=False,
        compare=False,
        kw_only=True,
    )


def error_from_exception(exc: BaseException) -> ToolError:
    if isinstance(exc, ToolError):
        return exc
    if isinstance(exc, ValueError):
        return ToolError(ErrorCode.INVALID_INPUT, str(exc))
    if isinstance(exc, OSError):
        return ToolError(ErrorCode.LOCAL_IO_ERROR, "Could not write the local report.")
    return ToolError(ErrorCode.UNEXPECTED_ERROR, "An unexpected problem prevented the audit from completing.")
