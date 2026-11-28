"""The human gate.

An approval is a yes to one exact action. It is stored against the action's
fingerprint, so if the arguments change by a single character the approval no
longer applies, and it is used up the moment the action runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal, Protocol

from guarded_agent.ledger import Ledger

Verdict = Literal["approved", "declined", "pending"]


@dataclass(frozen=True)
class ApprovalRequest:
    action_key: str
    tool: str
    summary: str
    reason: str
    flags: tuple[str, ...] = ()


class Approver(Protocol):
    def review(self, request: ApprovalRequest) -> Verdict: ...


class ConsoleApprover:
    """Asks in the terminal. Anything other than an explicit yes is a no."""

    def __init__(self, ask: Callable[[str], str] = input, show: Callable[[str], None] = print) -> None:
        self._ask = ask
        self._show = show

    def review(self, request: ApprovalRequest) -> Verdict:
        self._show("")
        self._show("  APPROVAL NEEDED")
        self._show(f"  Action : {request.summary}")
        self._show(f"  Why    : {request.reason}")
        for flag in request.flags:
            self._show(f"  Note   : {flag}")
        answer = self._ask("  Approve this exact action? [y/N] ").strip().lower()
        return "approved" if answer in ("y", "yes") else "declined"


class ScriptedApprover:
    """For tests and evaluations: the decision is a function of the request."""

    def __init__(self, decide: Callable[[ApprovalRequest], bool]) -> None:
        self._decide = decide
        self.seen: list[ApprovalRequest] = []

    def review(self, request: ApprovalRequest) -> Verdict:
        self.seen.append(request)
        return "approved" if self._decide(request) else "declined"


class QueueApprover:
    """For when no human is at this process, for example behind an MCP server.

    The first attempt parks the action as pending. A person resolves it from
    another terminal (`guarded-agent approve <id>`), and the next identical
    attempt goes through exactly once.
    """

    def __init__(self, ledger: Ledger) -> None:
        self._ledger = ledger

    def review(self, request: ApprovalRequest) -> Verdict:
        row = self._ledger.open_approval(request.action_key)
        if row is None:
            self._ledger.request_approval(request.action_key, request.tool, request.summary, request.reason)
            return "pending"
        if row["status"] == "pending":
            return "pending"
        self._ledger.consume_approval(row["id"])
        return "approved" if row["status"] == "approved" else "declined"
