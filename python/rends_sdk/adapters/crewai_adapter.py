"""
rends-agent-sdk — CrewAI Adapter

govern_crewai_tool() — wraps a CrewAI Tool with governance
RendsCrewAICallback — step callback for telemetry
"""
from __future__ import annotations

import asyncio
from typing import Any, Callable, Optional

from ..client import RendsClient
from ..types import ActionContext
from ..errors import GovernanceBlockError

FRAMEWORK = "crewai"


def govern_crewai_tool(
    client: RendsClient,
    tool: Any,
    resource_type: str = "tool",
    metadata_defaults: Optional[dict[str, Any]] = None,
) -> Any:
    """
    Wrap a CrewAI Tool with Rends governance.
    Blocked actions return an error string (CrewAI expects string returns).

    Example:
        from crewai_tools import SerperDevTool
        from rends_sdk.adapters import govern_crewai_tool

        search = SerperDevTool()
        governed = govern_crewai_tool(client, search, resource_type="web_search")
        agent = Agent(tools=[governed], ...)
    """
    original_run = tool._run if hasattr(tool, "_run") else None
    tool_name = getattr(tool, "name", "unknown_tool")
    tool_desc = getattr(tool, "description", "")
    meta = metadata_defaults or {}

    def governed_run(*args: Any, **kwargs: Any) -> str:
        params = kwargs.copy()
        if args:
            params["_positional_args"] = list(args)

        action = ActionContext(
            action_type="tool_call",
            action_name=tool_name,
            resource_type=resource_type,
            input_summary=str(params)[:8000],
            metadata={"source_framework": FRAMEWORK, **meta},
        )

        async def _run():
            try:
                result = await client.govern(
                    action,
                    lambda _p: _call_original(original_run, args, kwargs),
                    FRAMEWORK,
                )
                return result.result
            except GovernanceBlockError as e:
                return f"[GOVERNANCE BLOCKED] {e.check.violations[0].message if e.check.violations else 'Policy violation'}"

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                return pool.submit(asyncio.run, _run()).result()
        return asyncio.run(_run())

    tool._run = governed_run
    return tool


def _call_original(fn: Optional[Callable], args: tuple, kwargs: dict) -> Any:
    if fn is None:
        return "[ERROR] Original tool function not found"
    return fn(*args, **kwargs)


class RendsCrewAICallback:
    """
    CrewAI step callback for monitor-only telemetry.

    Example:
        callback = RendsCrewAICallback(client)
        crew = Crew(agents=[...], tasks=[...], step_callback=callback.on_step)
    """

    def __init__(self, client: RendsClient, resource_type: str = "tool"):
        self._client = client
        self._resource_type = resource_type

    def on_step(self, step_output: Any) -> None:
        tool_name = getattr(step_output, "tool", None)
        if not tool_name:
            return

        tool_input = getattr(step_output, "tool_input", "")
        action = ActionContext(
            action_type="tool_call",
            action_name=str(tool_name),
            resource_type=self._resource_type,
            input_summary=str(tool_input)[:8000],
            metadata={"source_framework": FRAMEWORK},
        )

        async def _emit():
            try:
                await self._client.policy_check(action)
            except Exception:
                pass

        try:
            loop = asyncio.get_running_loop()
            loop.create_task(_emit())
        except RuntimeError:
            asyncio.run(_emit())
