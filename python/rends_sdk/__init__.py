"""
rends-agent-sdk — Runtime interception SDK for AI agent governance
"""
from .client import RendsClient
from .types import (
    RendsClientConfig, ActionContext, CheckActionResponse, CheckStatus,
    RiskLevel, RuleViolation, GovernResult, ExecutionResult, EnforcementMode,
)
from .errors import (
    RendsError, GovernanceBlockError, ApiError,
    PolicyCheckTimeoutError, ConfigError,
)

__version__ = "1.0.0"

__all__ = [
    "RendsClient", "RendsClientConfig", "ActionContext",
    "CheckActionResponse", "CheckStatus", "RiskLevel", "RuleViolation",
    "GovernResult", "ExecutionResult", "EnforcementMode",
    "RendsError", "GovernanceBlockError", "ApiError",
    "PolicyCheckTimeoutError", "ConfigError",
]
