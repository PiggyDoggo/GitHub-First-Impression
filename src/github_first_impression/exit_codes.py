"""Stable process exit codes for agent and shell integrations."""

from enum import IntEnum


class ExitCode(IntEnum):
    PASS = 0
    QUALITY_GATE_FAILED = 1
    TOOL_ERROR = 2
