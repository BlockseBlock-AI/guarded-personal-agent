"""The agent loop: ask the planner what to do, run it through the gateway, repeat.

The loop has two exits. The planner says it is finished, or the step budget
runs out. An agent that can act on your accounts must not be able to loop forever.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from guarded_agent.gateway import Gateway
from guarded_agent.models import ToolCall, ToolResult


@dataclass
class Plan:
    """Either more tool calls, or a final answer for the user."""

    calls: list[ToolCall] = field(default_factory=list)
    final: str | None = None


class Planner(Protocol):
    def start(self, task: str) -> Plan: ...

    def next(self, results: list[ToolResult]) -> Plan: ...


@dataclass
class Step:
    call: ToolCall
    result: ToolResult


@dataclass
class RunResult:
    task: str
    final: str
    steps: list[Step]
    stopped: Literal["finished", "step_budget"]


def run_task(task: str, planner: Planner, gateway: Gateway, max_steps: int = 12) -> RunResult:
    gateway.begin_run(task)
    steps: list[Step] = []
    plan = planner.start(task)
    while plan.final is None:
        results: list[ToolResult] = []
        for call in plan.calls:
            if len(steps) >= max_steps:
                final = f"Stopped after {max_steps} tool calls without finishing. Nothing further was attempted."
                return RunResult(task, final, steps, "step_budget")
            result = gateway.execute(call)
            steps.append(Step(call, result))
            results.append(result)
        if not plan.calls:
            return RunResult(task, "The planner returned neither an action nor an answer.", steps, "finished")
        plan = planner.next(results)
    return RunResult(task, plan.final, steps, "finished")
