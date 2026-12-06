"""The result message of a main-agent tool call."""

import json
from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.messages import ToolMessage


def tool_message(
    runtime: ToolRuntime, payload: dict[str, Any], name: str | None = None
) -> ToolMessage:
    """`payload` as JSON, answering the runtime's tool call. A `name` marks the message for
    the stream (a save)."""
    return ToolMessage(
        json.dumps(payload, ensure_ascii=False), tool_call_id=runtime.tool_call_id, name=name
    )
