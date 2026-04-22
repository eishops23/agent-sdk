"""
rends-agent-sdk — RendsClient

5-stage governance pipeline matching production API:
  POST /v1/compliance/check-action  → { orgId, agentId, actionType, actionName, resourceType, input_summary }
  POST /v1/telemetry/ingest         → agent_actions with hash chain
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import httpx

from .types import (
    ActionContext,
    CheckActionResponse,
    CheckStatus,
    EnforcementMode,
    ExecutionResult,
    GovernResult,
    RendsClientConfig,
    RiskLevel,
    RuleViolation,
)
from .errors import (
    ApiError,
    ConfigError,
    GovernanceBlockError,
    PolicyCheckTimeoutError,
)

__version__ = "1.0.0"


class RendsClient:
    """
    AI Agent Governance Client.

    Example:
        async with RendsClient(RendsClientConfig(
            api_key="ac_live_...",
            org_id="uuid",
            agent_id="uuid",
        )) as client:
            result = await client.govern(
                ActionContext(
                    action_type="database_query",
                    action_name="select_users",
                    resource_type="customer_records",
                    input_summary="SELECT * FROM users WHERE region = us-east-1",
                ),
                tool_fn=lambda params: db.query(params.get("query", "")),
            )
    """

    def __init__(self, config: RendsClientConfig):
        if not config.api_key or not config.api_key.startswith("ac_live_"):
            raise ConfigError("api_key must start with ac_live_")
        if not config.org_id:
            raise ConfigError("org_id is required")
        if not config.agent_id:
            raise ConfigError("agent_id is required")

        self.config = config
        self.config.endpoint = config.endpoint.rstrip("/")
        self._http = httpx.AsyncClient(
            timeout=config.timeout_s,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {config.api_key}",
                "X-Agent-ID": config.agent_id,
                "X-SDK-Version": __version__,
                **config.headers,
            },
        )
        self._telemetry_buffer: list[dict] = []

    async def close(self):
        await self.drain()
        await self._http.aclose()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()

    # ─── Primary API ─────────────────────────────────────────

    async def govern(
        self,
        action: ActionContext,
        tool_fn: Callable,
        framework: str = "direct",
    ) -> GovernResult:
        start = time.perf_counter()

        # Stage 2+3: policyCheck
        try:
            check = await self.policy_check(action)
        except Exception:
            if self.config.fail_open:
                check = CheckActionResponse(
                    allowed=True, status=CheckStatus.PASS, violations=[], warnings=[]
                )
            else:
                raise

        # Stage 4: executionGate
        exec_result = await self._execution_gate(check, action, tool_fn)
        total_ms = round((time.perf_counter() - start) * 1000)

        # Stage 5: telemetryEmit
        tel_status = (
            "blocked" if check.status == CheckStatus.BLOCK
            else "completed" if exec_result.success
            else "failed"
        )
        risk = (
            RiskLevel.HIGH if check.status == CheckStatus.BLOCK
            else RiskLevel.MEDIUM if check.status == CheckStatus.WARN
            else RiskLevel.LOW
        )
        reasoning = None
        if check.violations:
            reasoning = check.violations[0].message
        elif check.warnings:
            reasoning = check.warnings[0].message

        tel_id = await self._telemetry_emit(
            action, exec_result, tel_status, risk.value,
            check.status.value, reasoning, framework,
            immediate=(check.status == CheckStatus.BLOCK),
        )

        if self.config.on_decision:
            self.config.on_decision(action, check, exec_result)

        return GovernResult(
            allowed=check.allowed,
            status=check.status,
            executed=exec_result.success or exec_result.error is not None,
            result=exec_result.value,
            check=check,
            telemetry_action_id=tel_id,
            total_ms=total_ms,
        )

    # ─── Pipeline Stages ─────────────────────────────────────

    async def policy_check(self, action: ActionContext) -> CheckActionResponse:
        """Stages 2+3: Call check-action and parse response."""
        url = f"{self.config.endpoint}/compliance/check-action"
        body = {
            "orgId": self.config.org_id,
            "agentId": self.config.agent_id,
            "actionType": action.action_type,
            "actionName": action.action_name,
            "resourceType": action.resource_type,
            "input_summary": action.input_summary or "",
        }

        raw = await self._http_post(url, body)

        violations = [
            RuleViolation(
                rule_id=str(v.get("ruleId", "")),
                rule_name=str(v.get("ruleName", "")),
                action_type=str(v.get("actionType", "")),
                message=str(v.get("message", "")),
                severity=str(v.get("severity", "")),
            )
            for v in (raw.get("violations") or [])
            if isinstance(v, dict)
        ]
        warnings = [
            RuleViolation(
                rule_id=str(v.get("ruleId", "")),
                rule_name=str(v.get("ruleName", "")),
                action_type=str(v.get("actionType", "")),
                message=str(v.get("message", "")),
                severity=str(v.get("severity", "")),
            )
            for v in (raw.get("warnings") or [])
            if isinstance(v, dict)
        ]

        raw_status = str(raw.get("status", "pass"))
        status = CheckStatus(raw_status) if raw_status in ("pass", "warn", "block") else CheckStatus.PASS

        return CheckActionResponse(
            allowed=bool(raw.get("allowed", True)),
            status=status,
            violations=violations,
            warnings=warnings,
        )

    async def check_policy(self, action: ActionContext) -> CheckActionResponse:
        """Pre-flight check without execution."""
        return await self.policy_check(action)

    async def drain(self):
        """Flush pending telemetry. Call before process exit."""
        if not self._telemetry_buffer:
            return
        batch = self._telemetry_buffer[:]
        self._telemetry_buffer.clear()
        try:
            await self._http_post(
                f"{self.config.endpoint}/telemetry/ingest/batch",
                {"actions": batch},
            )
        except Exception:
            pass  # Fire-and-forget

    # ─── Internal ────────────────────────────────────────────

    async def _execution_gate(
        self, check: CheckActionResponse, action: ActionContext, tool_fn: Callable,
    ) -> ExecutionResult:
        mode = self.config.mode

        if mode == EnforcementMode.DRY_RUN:
            label = "blocked" if check.status == CheckStatus.BLOCK else "executed"
            return ExecutionResult(success=True, output_summary=f"[dry-run] Would have {label}")

        if mode == EnforcementMode.ENFORCE and check.status == CheckStatus.BLOCK:
            raise GovernanceBlockError(check, action)

        start = time.perf_counter()
        try:
            if asyncio.iscoroutinefunction(tool_fn):
                value = await tool_fn(action.metadata or {})
            else:
                value = tool_fn(action.metadata or {})
            ms = round((time.perf_counter() - start) * 1000)
            summary = _summarize(value)
            return ExecutionResult(success=True, output_summary=summary, duration_ms=ms, value=value)
        except Exception as e:
            ms = round((time.perf_counter() - start) * 1000)
            if self.config.on_error:
                self.config.on_error(e, action)
            return ExecutionResult(success=False, error=str(e), duration_ms=ms)

    async def _telemetry_emit(
        self,
        action: ActionContext,
        result: ExecutionResult,
        status: str,
        risk_level: str,
        compliance_status: str,
        reasoning: Optional[str],
        framework: str,
        immediate: bool = False,
    ) -> Optional[str]:
        input_hash = self._compute_input_hash(action)
        payload = {
            "agentId": self.config.agent_id,
            "actionType": action.action_type,
            "actionName": action.action_name,
            "inputHash": input_hash,
            "outputSummary": result.output_summary,
            "reasoning": reasoning,
            "status": status,
            "riskLevel": risk_level,
            "complianceStatus": compliance_status,
            "durationMs": result.duration_ms if result.duration_ms else None,
            "tokenUsage": result.token_usage,
            "parentActionId": (action.metadata or {}).get("parent_action_id"),
            "framework": framework,
            "sdkVersion": __version__,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        if immediate:
            try:
                raw = await self._http_post(
                    f"{self.config.endpoint}/telemetry/ingest", payload,
                )
                return raw.get("actionId")
            except Exception:
                return None
        else:
            self._telemetry_buffer.append(payload)
            if len(self._telemetry_buffer) >= 10:
                await self.drain()
            return None

    async def _http_post(self, url: str, body: dict) -> dict:
        last_error: Optional[Exception] = None
        for attempt in range(self.config.retries + 1):
            try:
                resp = await self._http.post(url, json=body)

                if resp.status_code >= 400 and resp.status_code < 500:
                    data = resp.json()
                    err = data.get("error", {})
                    raise ApiError(
                        resp.status_code,
                        str(err.get("code", f"HTTP_{resp.status_code}")),
                        str(err.get("message", resp.reason_phrase)),
                        err.get("details"),
                    )

                if not resp.is_success:
                    raise ApiError(resp.status_code, f"HTTP_{resp.status_code}", resp.reason_phrase)

                return resp.json()

            except httpx.TimeoutException:
                raise PolicyCheckTimeoutError(self.config.timeout_s)
            except ApiError:
                raise
            except Exception as e:
                last_error = e
                if attempt < self.config.retries:
                    await asyncio.sleep(0.2 * (attempt + 1))
                    continue

        raise last_error or ApiError(0, "UNKNOWN", "Request failed after retries")

    def _compute_input_hash(self, action: ActionContext) -> str:
        data = {
            "actionName": action.action_name,
            "actionType": action.action_type,
            "inputSummary": action.input_summary or "",
            "resourceType": action.resource_type,
        }
        canonical = json.dumps(data, sort_keys=True)
        return hashlib.sha256(canonical.encode()).hexdigest()


def _summarize(value: Any) -> str:
    if value is None:
        return ""
    s = str(value) if not isinstance(value, str) else value
    return s[:1021] + "..." if len(s) > 1024 else s
