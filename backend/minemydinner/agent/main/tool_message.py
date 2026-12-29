"""The result message of a main-agent tool call, and the result of a tool that needs a plan
when the thread has none."""

import json
from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.messages import ToolMessage
from langgraph.types import Command


def tool_message(
    runtime: ToolRuntime, payload: dict[str, Any], name: str | None = None
) -> ToolMessage:
    """`payload` as JSON, answering the runtime's tool call. A `name` marks the message for
    the stream (a save)."""
    return ToolMessage(
        json.dumps(payload, ensure_ascii=False), tool_call_id=runtime.tool_call_id, name=name
    )


def has_dishes(plan: dict | None) -> bool:
    """Whether the current plan holds a dish: the tools that change a plan need one."""
    return bool(plan and plan.get("recipes"))


def no_plan_command(runtime: ToolRuntime, **extra: Any) -> Command:
    """The result of a tool that needs a plan with dishes when there is none: `no_plan`,
    with `extra` after the status."""
    return Command(update={"messages": [tool_message(runtime, {"status": "no_plan", **extra})]})
