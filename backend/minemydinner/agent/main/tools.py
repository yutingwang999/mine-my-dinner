"""The main agent's whole tool surface and its version."""

from langchain_core.tools import BaseTool

from minemydinner.agent.main.tools_action import ACTION_TOOLS
from minemydinner.agent.main.tools_button import BUTTON_TOOLS
from minemydinner.agent.main.tools_change import CHANGE_TOOLS
from minemydinner.agent.main.tools_conditions import CONDITION_TOOLS
from minemydinner.agent.main.tools_counts import COUNT_TOOLS
from minemydinner.agent.main.tools_diners import DINER_TOOLS
from minemydinner.agent.main.tools_memory import MEMORY_TOOLS
from minemydinner.agent.main.tools_plan import PLAN_TOOLS
from minemydinner.agent.main.tools_read import READ_TOOLS
from minemydinner.planning.tools import tools_version

ALL_TOOLS: list[BaseTool] = (
    READ_TOOLS
    + PLAN_TOOLS
    + CHANGE_TOOLS
    + CONDITION_TOOLS
    + COUNT_TOOLS
    + DINER_TOOLS
    + BUTTON_TOOLS
    + ACTION_TOOLS
    + MEMORY_TOOLS
)
# The main agent's model-facing tool surface.
MAIN_TOOLS_VERSION = tools_version(ALL_TOOLS, [])
