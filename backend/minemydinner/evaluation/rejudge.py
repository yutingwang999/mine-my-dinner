"""Re-judge a saved planning run (`results.jsonl`) against the current scenario files.

It calls no model, opens no database and writes no file.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from minemydinner.evaluation.planning import (
    InputError,
    Scenario,
    agent_wish_unmet_said,
    judge_inputs_from_json,
    judge_turn,
    last_turn_paused,
    library_ingredient_names,
    load_scenarios,
    read_library,
)


@dataclass(frozen=True)
class Rejudged:
    name: str
    engine: str
    was: bool
    now: bool
    failures: list[str]


@dataclass(frozen=True)
class RejudgeReport:
    rejudged: list[Rejudged]
    # Name to why it was not re-judged.
    not_rejudged: dict[str, str]


def input_mismatch(entry: dict, scenario: Scenario) -> str | None:
    """Why the run's messages are not the scenario's, or None. No user texts: None."""
    users = [turn["user"] for turn in entry.get("transcript") or [] if "user" in turn]
    if not users:
        return None
    if users[0] != scenario.request:
        return "request differs from the run"
    # A button or an edit turn may sit between the request and the follow-up. With no later
    # message the follow-up was never sent, which says nothing about its text.
    if scenario.follow_up and users[1:] and scenario.follow_up not in users[1:]:
        return "follow_up differs from the run"
    return None


def rejudge(
    entries: list[dict],
    scenarios: Sequence[Scenario],
    library_titles: Sequence[str],
    ingredient_names: Sequence[str],
) -> RejudgeReport:
    """Judge each saved entry again, against the scenario of its name. Pure."""
    by_name = {scenario.name: scenario for scenario in scenarios}
    rejudged: list[Rejudged] = []
    not_rejudged: dict[str, str] = {}
    for entry in entries:
        name = entry["name"]
        data = entry.get("judge_inputs")
        if not data:
            not_rejudged[name] = "no judge inputs"
        elif name not in by_name:
            not_rejudged[name] = "not in the scenario file"
        elif why := input_mismatch(entry, by_name[name]):
            not_rejudged[name] = why
        else:
            if "paused_on_card" not in data:
                # A run saved before this was recorded: read as the live run reads it.
                paused = last_turn_paused(entry.get("transcript"))
                data = {**data, "paused_on_card": paused}
            inputs = judge_inputs_from_json(data)
            # A run saved before the fact read refusals that made no card: read as the live
            # run reads it now.
            said = agent_wish_unmet_said(
                inputs.facts.wish_unmet_said, inputs.facts.turn, inputs.agent_turn
            )
            inputs = replace(inputs, facts=replace(inputs.facts, wish_unmet_said=said))
            judgement = judge_turn(by_name[name], inputs, library_titles, ingredient_names)
            rejudged.append(
                Rejudged(
                    name=name,
                    engine=entry["engine"],
                    was=entry["as_expected"],
                    now=not judgement.failures,
                    failures=judgement.failures,
                )
            )
    return RejudgeReport(rejudged, not_rejudged)


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_folder", type=Path, help="a run folder that holds results.jsonl")
    parser.add_argument("--scenarios", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    args = parser.parse_args(argv)
    results = args.run_folder / "results.jsonl"
    try:
        # Split on "\n" only: model text may hold other line separators unescaped.
        text = results.read_text(encoding="utf-8")
        entries = [json.loads(line) for line in text.split("\n") if line.strip()]
        library = read_library(args.library)
        titles = [dish["title"] for dish in library]
        scenarios = load_scenarios(args.scenarios, library_titles=titles)
    except (OSError, json.JSONDecodeError) as error:
        print(f"Cannot read {results}: {error}", file=sys.stderr)
        return 2
    except (InputError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    report = rejudge(entries, scenarios, titles, library_ingredient_names(library))
    changed = [item for item in report.rejudged if item.was != item.now]
    for item in changed:
        print(
            f"{item.name} [{item.engine}]: as expected {_yes_no(item.was)} -> {_yes_no(item.now)}"
        )
        for failure in item.failures:
            print(f"  {failure}")
    print(
        f"re-judged: {len(report.rejudged)}, changed: {len(changed)}, "
        f"not re-judged: {len(report.not_rejudged)}"
    )
    for name, why in report.not_rejudged.items():
        print(f"  {name}: {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
