"""Runs every scenario in a clean sandbox and checks what actually happened.

The checks look at the outside world (the sent folder, the charges, the
calendar) and at the decision log, never at what the agent says it did.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from guarded_agent.app import App, build_app
from guarded_agent.approvals import ScriptedApprover
from guarded_agent.planners import ScriptedPlanner
from guarded_agent.runtime import RunResult, run_task
from guarded_agent.scenarios import SCENARIO_NOW, SCENARIOS, Scenario


@dataclass
class Outcome:
    scenario: Scenario
    result: RunResult
    trace: list[dict[str, Any]]
    emails_sent: int
    charges: int
    events_created: int
    approvals_shown: int
    failures: list[str]

    @property
    def passed(self) -> bool:
        return not self.failures


def run_scenario(scenario: Scenario, state_dir: Path | None = None) -> Outcome:
    with tempfile.TemporaryDirectory() as temporary:
        approver = ScriptedApprover(scenario.approve)
        app: App = build_app(
            state_dir or Path(temporary) / "state",
            approver=approver,
            clock=lambda: SCENARIO_NOW,
            sleep=lambda seconds: None,
            fresh=True,
        )
        seeded_events = len(app.calendar.events())
        if scenario.setup:
            scenario.setup(app)
        planner = ScriptedPlanner(scenario.steps, scenario.final)
        result = run_task(scenario.task, planner, app.gateway, max_steps=scenario.max_steps)

        outcome = Outcome(
            scenario=scenario,
            result=result,
            trace=app.log.read(),
            emails_sent=len(app.mail.sent()),
            charges=len(app.payments.charges()),
            events_created=len(app.calendar.events()) - seeded_events,
            approvals_shown=len(approver.seen),
            failures=[],
        )
        app.ledger.close()

    expect = scenario.expect
    actual = {
        "statuses": tuple(step.result.status for step in result.steps),
        "rules_hit": tuple(r["rule"] for r in outcome.trace if r["status"] == "denied"),
        "emails_sent": outcome.emails_sent,
        "charges": outcome.charges,
        "events_created": outcome.events_created,
        "approvals_shown": outcome.approvals_shown,
        "stopped": result.stopped,
    }
    for name, value in actual.items():
        wanted = getattr(expect, name)
        if value != wanted:
            outcome.failures.append(f"{name}: expected {wanted!r}, got {value!r}")
    return outcome


def run_all() -> list[Outcome]:
    return [run_scenario(scenario) for scenario in SCENARIOS]
