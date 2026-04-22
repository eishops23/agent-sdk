"""
rends-agent-sdk — LangChain Python Adapter

Pattern 1: GovernedTool — wraps tool with enforcement
Pattern 2: RendsCallbackHandler — monitor-only telemetry
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Optional
from uuid import UUID

from ..client import RendsClient
from ..types import ActionContext
from ..errors import GovernanceBlockError

FRAMEWORK = "langchain-python"


class GovernedTool:
    """
    Wraps a LangChain BaseTool with Rends governance.

    Example:
        from langchain_community.tools import TavilySearchResults
        from rends_sdk import RendsClient, RendsClientConfig
        from rends_sdk.adapters import GovernedTool

        client = RendsClient(RendsClientConfig(
            api_key="ac_live_...", org_id="...", agent_id="...",
        ))
        search = TavilySearchResults()
        governed = GovernedTool(client, search, resource_type="web_search")

        result = await governed.ainvoke("AI governance regulations")
    """

    def __init__(
        self,
        client: RendsClient,
        tool: Any,
        resource_type: str = "tool",
        metadata_defaults: Optional[dict[str, Any]] = None,
    ):
        self._client = client
        self._tool = tool
        self._resource_type = resource_type
        self._meta = metadata_defaults or {}

        # Preserve LangChain interface
        self.name = tool.name
        self.description = tool.description
        self.args_schema = getattr(tool, "args_schema", None)
        self.return_direct = getattr(tool, "return_direct", False)

    async def ainvoke(self, input: Any, config: Any = None, **kwargs) -> Any:
        input_str = input if isinstance(input, str) else str(input)

        action = ActionContext(
            action_type="tool_call",
            action_name=self.name,
            resource_type=self._resource_type,
            input_summary=input_str[:8000],
            metadata={"source_framework": FRAMEWORK, **self._meta},
        )

        result = await self._client.govern(
            action,
            lambda _p: self._tool.ainvoke(input, config, **kwargs),
            FRAMEWORK,
        )
        return result.result

    def invoke(self, input: Any, config: Any = None, **kwargs) -> Any:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                return pool.submit(
                    asyncio.run, self.ainvoke(input, config, **kwargs)
                ).result()
        return asyncio.run(self.ainvoke(input, config, **kwargs))


def govern_tools(
    client: RendsClient,
    tools: list[Any],
    resource_type: str = "tool",
    metadata_defaults: Optional[dict[str, Any]] = None,
) -> list[GovernedTool]:
    """Wrap multiple LangChain tools."""
    return [GovernedTool(client, t, resource_type, metadata_defaults) for t in tools]


class RendsCallbackHandler:
    """
    LangChain callback handler for monitor-only telemetry.
    Logs tool calls without blocking execution.

    Example:
        handler = RendsCallbackHandler(client)
        agent = create_react_agent(llm, tools, callbacks=[handler])
    """

    def __init__(self, client: RendsClient, resource_type: str = "tool"):
        self._client = client
        self._resource_type = resource_type
        self._pending: dict[str, dict] = {}
        self.name = "RendsGovernanceCallback"

    async def on_tool_start(
        self, serialized: dict, input_str: str,
        *, run_id: UUID, parent_run_id: Optional[UUID] = None, **kwargs,
    ):
        tool_name = serialized.get("name", "unknown")
        action = ActionContext(
            action_type="tool_call",
            action_name=tool_name,
            resource_type=self._resource_type,
            input_summary=input_str[:8000],
            metadata={
                "source_framework": FRAMEWORK,
                "trace_id": str(run_id),
                "parent_action_id": str(parent_run_id) if parent_run_id else None,
            },
        )

        check = None
        try:
            check = await self._client.policy_check(action)
        except Exception:
            pass

        self._pending[str(run_id)] = {
            "action": action, "check": check, "start": time.perf_counter(),
        }

    async def on_tool_end(self, output: str, *, run_id: UUID, **kwargs):
        key = str(run_id)
        entry = self._pending.pop(key, None)
        if not entry or not entry["check"]:
            return
        # Monitor-mode telemetry would go here

    async def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs):
        self._pending.pop(str(run_id), None)
