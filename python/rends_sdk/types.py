"""
rends-agent-sdk — Type Definitions
Matches: comply check-action API, govern.agent_actions schema
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Awaitable, Optional


class EnforcementMode(str, Enum):
    ENFORCE = "enforce"
    MONITOR = "monitor"
    DRY_RUN = "dry-run"


class CheckStatus(str, Enum):
    PASS = "pass"
    WARN = "warn"
    BLOCK = "block"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass
class RendsClientConfig:
    api_key: str
    org_id: str
    agent_id: str
    endpoint: str = "https://agentcompliant.ai/api"
    mode: EnforcementMode = EnforcementMode.ENFORCE
    timeout_s: float = 10.0
    retries: int = 2
    fail_open: bool = False
    headers: dict[str, str] = field(default_factory=dict)
    on_decision: Optional[Callable] = None
    on_error: Optional[Callable] = None


@dataclass
class ActionContext:
    """Matches check-action Zod schema fields."""
    action_type: str       # actionType (max 200)
    action_name: str       # actionName (max 500)
    resource_type: str     # resourceType (max 200)
    input_summary: str = ""  # input_summary (max 8000)
    metadata: Optional[dict[str, Any]] = None


@dataclass
class RuleViolation:
    rule_id: str
    rule_name: str
    action_type: str
    message: str
    severity: str


@dataclass
class CheckActionResponse:
    """Matches RealTimeCheckActionResult from comply engine."""
    allowed: bool
    status: CheckStatus
    violations: list[RuleViolation]
    warnings: list[RuleViolation]


@dataclass
class ExecutionResult:
    success: bool
    duration_ms: float = 0
    output_summary: Optional[str] = None
    token_usage: Optional[dict[str, int]] = None
    error: Optional[str] = None
    value: Any = None


@dataclass
class GovernResult:
    allowed: bool
    status: CheckStatus
    executed: bool
    result: Any = None
    check: Optional[CheckActionResponse] = None
    telemetry_action_id: Optional[str] = None
    total_ms: float = 0


ToolFunction = Callable[..., Any]
AsyncToolFunction = Callable[..., Awaitable[Any]]
