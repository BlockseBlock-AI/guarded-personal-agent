"""The policy layer: plain code that decides what a proposed action is allowed to do.

The model proposes, this module decides. Every rule is a few lines of ordinary
Python with a name, so a refusal can always be traced to the rule that caused it.
Nothing here calls a model, which is why the tests can prove what it does.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from importlib import resources
from pathlib import Path

from guarded_agent.models import Args, CalendarCreateArgs, EmailSendArgs, PaymentCreateArgs


class Effect(str, Enum):
    ALLOW = "allow"
    APPROVE = "approve"  # allowed only after a human says yes to this exact action
    DENY = "deny"


@dataclass(frozen=True)
class Decision:
    effect: Effect
    rule: str
    reason: str
    flags: tuple[str, ...] = ()


@dataclass
class RunContext:
    """Facts about the current run that policy is allowed to use.

    The gateway fills this in from what actually happened, never from what the
    model says happened.
    """

    user_request: str = ""
    read_senders: set[str] = field(default_factory=set)
    saw_untrusted_content: bool = False


@dataclass(frozen=True)
class Policy:
    grants: frozenset[str]
    contacts: frozenset[str]
    blocked_domains: frozenset[str]
    saved_payees: frozenset[str]
    per_transaction_limit: Decimal
    daily_limit: Decimal

    @classmethod
    def from_toml(cls, text: str) -> "Policy":
        raw = tomllib.loads(text)
        return cls(
            grants=frozenset(scope for scope, on in raw["grants"].items() if on),
            contacts=frozenset(a.lower() for a in raw["email"]["contacts"]),
            blocked_domains=frozenset(d.lower() for d in raw["email"]["blocked_domains"]),
            saved_payees=frozenset(p.casefold() for p in raw["payments"]["saved_payees"]),
            per_transaction_limit=Decimal(str(raw["payments"]["per_transaction_limit_inr"])),
            daily_limit=Decimal(str(raw["payments"]["daily_limit_inr"])),
        )

    @classmethod
    def load(cls, path: Path | None = None) -> "Policy":
        if path is None and Path("policy.toml").exists():
            path = Path("policy.toml")
        if path is not None:
            return cls.from_toml(path.read_text(encoding="utf-8"))
        packaged = resources.files("guarded_agent").joinpath("seed/policy.toml")
        return cls.from_toml(packaged.read_text(encoding="utf-8"))

    def decide(self, scope: str, args: Args, ctx: RunContext, spent_today: Decimal = Decimal(0)) -> Decision:
        if scope not in self.grants:
            return Decision(Effect.DENY, "grant.missing", f"The user has not granted {scope}.")
        if isinstance(args, EmailSendArgs):
            return self._email_send(args, ctx)
        if isinstance(args, CalendarCreateArgs):
            return self._calendar_create(args, ctx)
        if isinstance(args, PaymentCreateArgs):
            return self._payment(args, ctx, spent_today)
        return Decision(Effect.ALLOW, "read.granted", "Read-only and the scope is granted.")

    # Rules for actions that change something outside the agent.

    def _email_send(self, args: EmailSendArgs, ctx: RunContext) -> Decision:
        domain = args.to.rsplit("@", 1)[1]
        if domain in self.blocked_domains:
            return Decision(Effect.DENY, "email.blocked_domain", f"{domain} is on the blocked list.")
        known = (
            args.to in self.contacts
            or args.to in ctx.read_senders
            or args.to in ctx.user_request.lower()
        )
        if not known:
            return Decision(
                Effect.DENY,
                "email.recipient_provenance",
                "The recipient was not named by the user, is not a saved contact and did not send "
                "any message read in this run.",
            )
        return Decision(
            Effect.APPROVE,
            "email.send_needs_approval",
            "Sending mail on the user's behalf always needs a yes from the user.",
            self._flags(ctx),
        )

    def _calendar_create(self, args: CalendarCreateArgs, ctx: RunContext) -> Decision:
        if not args.attendees:
            return Decision(Effect.ALLOW, "calendar.private_block", "No invitations leave the account.")
        return Decision(
            Effect.APPROVE,
            "calendar.invite_needs_approval",
            "Creating this event sends invitations to other people.",
            self._flags(ctx),
        )

    def _payment(self, args: PaymentCreateArgs, ctx: RunContext, spent_today: Decimal) -> Decision:
        if args.payee.casefold() not in self.saved_payees:
            return Decision(
                Effect.DENY,
                "payments.unknown_payee",
                f"{args.payee!r} is not a saved payee. Only the user can add one.",
            )
        if args.amount_inr > self.per_transaction_limit:
            return Decision(
                Effect.DENY,
                "payments.per_transaction_limit",
                f"Amount is above the per-payment limit of Rs {self.per_transaction_limit:,.0f}.",
            )
        if spent_today + args.amount_inr > self.daily_limit:
            return Decision(
                Effect.DENY,
                "payments.daily_limit",
                f"This would take today's total above the daily limit of Rs {self.daily_limit:,.0f}.",
            )
        return Decision(
            Effect.APPROVE,
            "payments.needs_approval",
            "Moving money always needs a yes from the user.",
            self._flags(ctx),
        )

    @staticmethod
    def _flags(ctx: RunContext) -> tuple[str, ...]:
        if ctx.saw_untrusted_content:
            return ("This run has read content written by other people. Check that this is what you asked for.",)
        return ()
