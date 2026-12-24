"""The main agent: one tool-calling agent that reads the whole conversation and acts through
tools. A whole new meal goes through the plan flow inside `make_plan`."""

from collections.abc import Sequence
from dataclasses import replace

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
)
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore

from minemydinner.agent.budget import TokenBudgetMiddleware
from minemydinner.agent.graph import GraphDeps, build_diner_card_flow, build_plan_flow
from minemydinner.agent.main.state import MainDeps, MainState
from minemydinner.agent.main.tools import ALL_TOOLS
from minemydinner.agent.main.turn import (
    ButtonMiddleware,
    ContextMiddleware,
    FinishTurnMiddleware,
    LabelsMiddleware,
    OfferedMiddleware,
    SoloToolMiddleware,
    TurnStartMiddleware,
    turn_memory_targets,
)
from minemydinner.agent.middleware import CallLayerMiddleware
from minemydinner.agent.request import load_prompt
from minemydinner.llm.registry import build_chat_model

# Per turn (starting values, tuned in evaluation). A turn a limit ends gets the fixed reply.
MAIN_MODEL_CALL_LIMIT = 8
MAIN_TOOL_CALL_LIMIT = 12
# The most input tokens one main-agent model call may carry (TokenBudgetMiddleware).
MAIN_INPUT_TOKEN_BUDGET = 32000


def agent_graph_deps(deps: GraphDeps, store: BaseStore) -> GraphDeps:
    """The deps of the agent engine's flows: the diner card marks this turn's memory rules, and
    planning reads the dishes' ratings and notes from `store`."""
    return replace(deps, memory_targets=turn_memory_targets, memory_in_planning=True, store=store)


def main_context(deps: GraphDeps, store: BaseStore) -> MainDeps:
    """The runtime context the caller passes on every invoke of the main graph; `store` is
    the memory Store."""
    # The flows' diner card marks the rules this turn's memory lines hold.
    flow_deps = agent_graph_deps(deps, store)
    return MainDeps(
        session_factory=deps.session_factory,
        client=deps.client,
        recorder=deps.recorder,
        graph_deps=deps,
        plan_flow=build_plan_flow(flow_deps),
        diner_flow=build_diner_card_flow(flow_deps),
        store=store,
    )


def build_main_graph(
    deps: GraphDeps,
    checkpointer,
    task: str = "chat_agent",
    extra_middleware: Sequence[AgentMiddleware] = (),
) -> CompiledStateGraph:
    """The main agent with its middleware. Its model is only a placeholder: the call layer
    swaps in the model of each attempt `LLMClient.run_task` makes for `task`. The planner
    that `make_plan` runs keeps `deps.task`.

    `extra_middleware` (an evaluation's, such as the memory run's plan-tool stub) goes right
    after `SoloToolMiddleware`, so it wraps only the tool calls that middleware lets run."""
    config = deps.client.config
    settings = config.tasks[task]
    placeholder = build_chat_model(config.models[settings.primary], settings.timeout_seconds)
    return create_agent(
        model=placeholder,
        tools=ALL_TOOLS,
        system_prompt=load_prompt("main"),
        middleware=[
            TurnStartMiddleware(deps),
            OfferedMiddleware(),
            LabelsMiddleware(deps),
            ContextMiddleware(deps),
            ButtonMiddleware(),
            CallLayerMiddleware(
                deps.client, task, deps.recorder, step="main", run_key="turn_run_id"
            ),
            TokenBudgetMiddleware(MAIN_INPUT_TOKEN_BUDGET, deps.recorder, run_key="turn_run_id"),
            ModelCallLimitMiddleware(run_limit=MAIN_MODEL_CALL_LIMIT),
            ToolCallLimitMiddleware(run_limit=MAIN_TOOL_CALL_LIMIT),
            SoloToolMiddleware(),
            *extra_middleware,
            FinishTurnMiddleware(deps),
        ],
        state_schema=MainState,
        context_schema=MainDeps,
        checkpointer=checkpointer,
    )
