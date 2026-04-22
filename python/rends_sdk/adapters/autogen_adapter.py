"""
rends-agent-sdk — AutoGen Adapter

govern_autogen_tool() — wraps a function tool with governance
RendsAutoGenHook — agent reply hook for telemetry
"""
from __future__ import annotations

import asyncio
import functools
from typing import Any, Callable, Optional

from ..client import RendsClient
from ..types import ActionContext
from ..errors import GovernanceBlockError

FRAMEWORK = "autogen"


def govern_autogen_tool(
    client: RendsClient,
    func: Callable,
    tool_name: str,
    resource_type: str = "tool",
    metadata_defaults: Optional[dict[str, Any]] = None,
) -> Callable:
    """
    Wrap an AutoGen function tool with Rends governance.
    The wrapped function has the same signature but goes through policy check.

    Example:
        from rends_sdk.adapters import govern_autogen_tool

        def search_web(query: str) -> str:
            return tavily.search(query)

        governed_search = govern_autogen_tool(
            client, search_web, "search_web", resource_type="web_search"
        )

        # Register with AutoGen agent
        agent.register_function(
            function_map={"search_web": governed_search}
        )
    """
    meta = metadata_defaults or {}

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        input_str = str({"args": args, "kwargs": kwargs})[:8000]

        action = ActionContext(
            action_type="tool_call",
            action_name=tool_name,
            resource_type=resource_type,
            input_summary=input_str,
            metadata={"source_framework": FRAMEWORK, **meta},
        )

        async def _run():
            try:
                result = await client.govern(
                    action,
                    lambda _p: func(*args, **kwargs),
                    FRAMEWORK,
                )
                return result.result
            except GovernanceBlockError as e:
                reason = e.check.violations[0].message if e.check.violations else "Policy violation"
                return f"[GOVERNANCE BLOCKED] {reason}"

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                return pool.submit(asyncio.run, _run()).result()
        return asyncio.run(_run())

    return wrapper


class RendsAutoGenHook:
    """
    AutoGen agent hook for monitor-only governance telemetry.

    Intercepts reply functions to log tool usage.

    Example:
        hook = RendsAutoGenHook(client)
        agent = AssistantAgent(
            "assistant",
            llm_config=llm_config,
        )
        agent.register_hook("process_message_before_send", hook.before_send)
    """

    def __init__(self, client: RendsClient, resource_type: str = "tool"):
        self._client = client
        self._resource_type = resource_type

    def before_send(self, sender: Any, message: Any, recipient: Any, silent: bool) -> Any:
        """Hook for process_message_before_send — logs tool calls as telemetry."""
        # AutoGen messages can be dicts with function_call
        if isinstance(message, dict):
            fc = message.get("function_call")
            if fc and isinstance(fc, dict):
                tool_name = fc.get("name", "unknown")
                arguments = fc.get("arguments", "")

                action = ActionContext(
                    action_type="tool_call",
                    action_name=str(tool_name),
                    resource_type=self._resource_type,
                    input_summary=str(arguments)[:8000],
                    metadata={"source_framework": FRAMEWORK},
                )

                async def _check():
                    try:
                        await self._client.policy_check(action)
                    except Exception:
                        pass

                try:
                    loop = asyncio.get_running_loop()
                    loop.create_task(_check())
                except RuntimeError:
                    asyncio.run(_check())

        return message
