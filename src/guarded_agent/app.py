"""Wires the pieces together. Read this file to see who is allowed to hold what."""

from __future__ import annotations

import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Callable

from guarded_agent.approvals import Approver, ConsoleApprover, QueueApprover
from guarded_agent.gateway import Gateway
from guarded_agent.ledger import Clock, DecisionLog, Ledger
from guarded_agent.policy import Policy
from guarded_agent.providers import CalendarProvider, MailProvider, PaymentProvider
from guarded_agent.tools import build_tools
from guarded_agent.vault import Vault

SEED_FILES = ("mailbox.json", "calendar.json", "payments.json")


@dataclass
class App:
    gateway: Gateway
    mail: MailProvider
    calendar: CalendarProvider
    payments: PaymentProvider
    vault: Vault
    ledger: Ledger
    log: DecisionLog
    state_dir: Path


def build_app(
    state_dir: Path,
    approver: Approver | None = None,
    policy: Policy | None = None,
    queue_approvals: bool = False,
    clock: Clock = datetime.now,
    sleep: Callable[[float], None] = time.sleep,
    fresh: bool = False,
) -> App:
    if fresh and state_dir.exists():
        shutil.rmtree(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    seed = resources.files("guarded_agent").joinpath("seed")
    for name in SEED_FILES:
        target = state_dir / name
        if not target.exists():
            target.write_text(seed.joinpath(name).read_text(encoding="utf-8"), encoding="utf-8")

    mail = MailProvider(state_dir / "mailbox.json")
    calendar = CalendarProvider(state_dir / "calendar.json")
    payments = PaymentProvider(state_dir / "payments.json")

    # The "connect your account" step. One credential per scope, so the token
    # that can read mail cannot send it. They go straight into the vault.
    vault = Vault()
    vault.store("email:read", mail.issue_token("email:read"))
    vault.store("email:send", mail.issue_token("email:send"))
    vault.store("calendar:read", calendar.issue_token("calendar:read"))
    vault.store("calendar:write", calendar.issue_token("calendar:write"))
    vault.store("payments:create", payments.issue_token("payments:create"))

    ledger = Ledger(state_dir / "ledger.sqlite", clock)
    log = DecisionLog(state_dir / "decisions.jsonl", vault.secret_values, clock)
    if approver is None:
        # With nobody at the terminal (an MCP server, a background job) approvals queue up instead.
        approver = QueueApprover(ledger) if queue_approvals else ConsoleApprover()
    gateway = Gateway(
        tools=build_tools(mail, calendar, payments),
        policy=policy or Policy.load(),
        vault=vault,
        ledger=ledger,
        log=log,
        approver=approver,
        sleep=sleep,
        first_run_id=max((record["run"] for record in log.read()), default=0),
    )
    return App(gateway, mail, calendar, payments, vault, ledger, log, state_dir)
