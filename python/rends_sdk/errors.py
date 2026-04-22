"""rends-agent-sdk — Error Classes"""
from __future__ import annotations
from typing import Any, Optional
from .types import CheckActionResponse, ActionContext


class RendsError(Exception):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


class GovernanceBlockError(RendsError):
    def __init__(self, check: CheckActionResponse, action: ActionContext):
        reason = check.violations[0].message if check.violations else "Action blocked"
        super().__init__(reason, "GOVERNANCE_BLOCK")
        self.check = check
        self.action = action


class ApiError(RendsError):
    def __init__(self, status_code: int, ac_code: str, message: str, details: Any = None):
        super().__init__(message, "API_ERROR")
        self.status_code = status_code
        self.ac_code = ac_code
        self.details = details


class PolicyCheckTimeoutError(RendsError):
    def __init__(self, timeout_s: float):
        super().__init__(f"Policy check timed out after {timeout_s}s", "POLICY_CHECK_TIMEOUT")
        self.timeout_s = timeout_s


class ConfigError(RendsError):
    def __init__(self, message: str):
        super().__init__(message, "CONFIG_ERROR")
