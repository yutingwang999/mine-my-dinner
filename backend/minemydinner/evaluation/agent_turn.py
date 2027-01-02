"""The main agent's judged turn, for the planning evaluation: which tools it called, what
they returned, and the checks that follow from that.

It reads the thread's messages from the turn's start, not the turn record (Ruling P2): the
record has no result for a tool that returns a `Command`, and no model call for the injected
`apply_button` call, while the messages hold every attempted call and every result. Pure.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from minemydinner.agent.main.tools_action import OFFER_ACTION
from minemydinner.agent.main.tools_button import APPLY_BUTTON
from minemydinner.agent.main.tools_change import CHANGE_PLAN
from minemydinner.agent.main.tools_conditions import CHANGE_CONDITIONS
from minemydinner.agent.main.tools_counts import CHANGE_COUNTS
from minemydinner.agent.main.tools_diners import CHANGE_DINERS
from minemydinner.agent.main.tools_memory import OFFER_ALLERGY, SAVE_RULE
from minemydinner.agent.main.tools_plan import MAKE_PLAN
from minemydinner.agent.main.tools_read import SEARCH_RECIPES
from minemydinner.agent.main.turn import GUARANTEE_REPLY, LIMIT_REPLY

# A tool the agent no longer has (now `change_plan` with `confirm`): saved runs that are
# judged again still name it.
LEGACY_CONFIRM_CONFLICTS = "confirm_conflicts"
PLAN_TOOLS = frozenset({MAKE_PLAN})
CHANGE_TOOLS = frozenset(
    {
        CHANGE_PLAN,
        LEGACY_CONFIRM_CONFLICTS,
        CHANGE_CONDITIONS,
        CHANGE_COUNTS,
        CHANGE_DINERS,
        APPLY_BUTTON,
    }
)
# The memory tools whose rule line may change the plan: their result then reports its gaps.
RULE_TOOL_NAMES = frozenset({SAVE_RULE, OFFER_ALLERGY})

_QUESTION_MARKS = ("？", "?")
# The condition buttons of `offer_action` (every action but `import_recipes`).
CONDITION_BUTTONS = frozenset(
    {"switch_to_shopping", "drop_time_limit", "relax_split", "fewer_dishes", "relax_named"}
)


@dataclass(frozen=True)
class ToolUse:
    name: str
    # The tool message's JSON object; None without a message or with anything else in it.
    result: dict | None
    # The position of the model message that made the call: calls of one message share it,
    # and none of them saw another's result.
    message: int = 0


@dataclass(frozen=True)
class AgentTurn:
    uses: tuple[ToolUse, ...]

    def called(self) -> tuple[str, ...]:
        """The names of the attempted calls, in call order."""
        return tuple(use.name for use in self.uses)


def _result_object(content: object) -> dict | None:
    if not isinstance(content, str):
        return None
    try:
        value = json.loads(content)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def read_agent_turn(messages: Sequence[BaseMessage], start: int) -> AgentTurn:
    """The turn whose first message is at `start`: every call of its model messages, the
    ones with unreadable arguments included, each with its result."""
    turn = messages[start:]
    results = {
        message.tool_call_id: _result_object(message.content)
        for message in turn
        if isinstance(message, ToolMessage)
    }
    uses: list[ToolUse] = []
    for index, message in enumerate(turn, start):
        if not isinstance(message, AIMessage):
            continue
        uses += [
            ToolUse(call["name"], results.get(call["id"]), index) for call in message.tool_calls
        ]
        # A call whose arguments could not be read is never run, so it has no result.
        uses += [ToolUse(call["name"] or "", None, index) for call in message.invalid_tool_calls]
    return AgentTurn(tuple(uses))


def copied_card(values: Mapping) -> bool:
    """Whether the card of the judged turn's reply, if it has one, is only a copy of the
    current plan made to show an offered button: the turn offered an action and none of its
    tools made a card (`FinishTurnMiddleware`). Such a card's dishes and reasons are an
    earlier turn's. Read from the turn's own fields, since a plan-writing call that was
    refused makes no card either. Also true after a guarantee rollback or a limit stop, or when
    no offered button applied at the turn's end, where no copy was shown and the reply has no
    card, so nothing is read from it anyway."""
    return bool(values.get("turn_actions")) and values.get("turn_card") is None


def agent_turn_kind(turn: AgentTurn) -> tuple[str, str]:
    """The turn's kind and route."""
    called = set(turn.called())
    if called & PLAN_TOOLS:
        return "plan", "plan"
    if called & CHANGE_TOOLS:
        return "revision", "revise"
    return "none", "other"


def agent_question(turn: AgentTurn, reply: str) -> str | None:
    """How the turn asked the user something without a card: `needs_answers` when
    `make_plan` told the agent to ask, `text` when a turn that planned and changed nothing
    replied with a question mark, else None."""
    for use in turn.uses:
        if use.name == MAKE_PLAN and (use.result or {}).get("status") == "needs_answers":
            return "needs_answers"
    if set(turn.called()) & (PLAN_TOOLS | CHANGE_TOOLS):
        return None
    return "text" if any(mark in reply for mark in _QUESTION_MARKS) else None


def agent_count_failures(turn: AgentTurn) -> list[str] | None:
    """Whether the plan meets the stated counts, read from the last plan or change result
    that shows them; None (skipped) when there is none. Counts taken from the defaults are
    not checked."""
    for use in reversed(turn.uses):
        result = use.result
        if use.name not in PLAN_TOOLS | CHANGE_TOOLS or not result or "count_gaps" not in result:
            continue
        if result.get("target_from_defaults"):
            return []
        gaps = result["count_gaps"]
        surplus = result.get("count_surplus") or {}
        if any(gaps.values()) or any(surplus.values()):
            return [f"stated counts not met (gaps, surplus): {gaps}, {surplus}"]
        return []
    return None


def agent_refused_all(turn: AgentTurn) -> bool:
    """Whether every change the turn asked for was refused and none made a card: it called
    `change_plan` at least once, every `change_plan` result is `unchanged` with a non-empty
    `refused`, no change or rule tool's result is `changed`, and it called no `make_plan`. The
    tool result then told the agent why, and the plan the user sees is the earlier one, so the
    wish counts as not met and said (a fact of code; the reply's wording is not read). Only a
    `changed` status counts as a card: an `apply_button` result that planned anew reports
    another status and is not counted, since a button turn starts with that injected call."""
    if set(turn.called()) & PLAN_TOOLS:
        return False
    changes = [use.result for use in turn.uses if use.name == CHANGE_PLAN]
    if not changes:
        return False
    if any(
        use.name in CHANGE_TOOLS | RULE_TOOL_NAMES
        and (use.result or {}).get("status") == "changed"
        for use in turn.uses
    ):
        return False
    return all(
        result is not None and result.get("status") == "unchanged" and result.get("refused")
        for result in changes
    )


def agent_gap_unfillable(turn: AgentTurn) -> bool:
    """A gap nothing can fill, with the way out offered (user, 2027-01-02: judged by facts of
    code): the last change or rule result that shows `count_gaps` has a gap, every candidate
    list it carries is empty, and the turn showed a condition button (`offer_action` returned
    `offered`). The plan then does not meet the counts, as the workflow's refusal does not, and
    the stop is said by the button, so neither the stated-counts check nor the gap check
    counts it. A turn that called `make_plan` is not read."""
    if set(turn.called()) & PLAN_TOOLS:
        return False
    if not any(
        use.name == OFFER_ACTION
        and (use.result or {}).get("status") == "offered"
        and use.result.get("action") in CONDITION_BUTTONS
        for use in turn.uses
    ):
        return False
    for use in reversed(turn.uses):
        result = use.result or {}
        if use.name not in CHANGE_TOOLS | RULE_TOOL_NAMES or "count_gaps" not in result:
            continue
        if not any(result["count_gaps"].values()):
            return False
        candidates = result.get("candidates") or {}
        lists = [(entry or {}).get("dishes") for entry in candidates.values()]
        return bool(lists) and not any(lists)
    return False


def agent_gap_failures(turn: AgentTurn, reply: str, asked_by_card: bool) -> list[str]:
    """A plan the turn left short without asking: the last change or rule result that shows
    `count_gaps` has a gap, and the turn neither paused on a card at any point, resumed or not
    (`asked_by_card`), nor asked in `reply`. Gaps against a default target count. A turn that
    called `make_plan` is not checked. Nor is a turn whose plan the guarantee check put back,
    or one a limit ended (its reply is the fixed one): their results describe a plan the user
    never got, or a midway state. Not a must failure."""
    fixed = (*GUARANTEE_REPLY.values(), *LIMIT_REPLY.values())
    if set(turn.called()) & PLAN_TOOLS or reply in fixed:
        return []
    if asked_by_card or any(mark in reply for mark in _QUESTION_MARKS):
        return []
    for use in reversed(turn.uses):
        if use.name not in CHANGE_TOOLS | RULE_TOOL_NAMES or "count_gaps" not in (use.result or {}):
            continue
        gaps = use.result["count_gaps"]
        return [f"gap_left_unfilled: {gaps}"] if any(gaps.values()) else []
    return []


def agent_tool_failures(turn: AgentTurn, not_called: Sequence[str]) -> list[str]:
    """Calls the scenario rules out (`not_called`), and a search after `make_plan` reported
    that it found no plan, which fails on every turn."""
    failures = []
    names = list(dict.fromkeys(name for name in turn.called() if name in not_called))
    if names:
        failures.append(f"tools called that the scenario rules out: {names}")
    # The model message whose make_plan found no plan; only a later message saw that.
    no_plan: int | None = None
    for use in turn.uses:
        if use.name == SEARCH_RECIPES and no_plan is not None and use.message > no_plan:
            failures.append("search_recipes called after make_plan reported no_plan")
            break
        if use.name == MAKE_PLAN and (use.result or {}).get("status") == "no_plan":
            no_plan = use.message
    return failures


def turn_to_json(turn: AgentTurn) -> list[dict]:
    return [asdict(use) for use in turn.uses]


def turn_from_json(items: list[dict]) -> AgentTurn:
    uses = (ToolUse(item["name"], item["result"], item["message"]) for item in items)
    return AgentTurn(tuple(uses))
