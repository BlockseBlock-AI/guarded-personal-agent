"""The six tools the agent can ask for, each tied to exactly one permission scope."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from guarded_agent.models import (
    Args,
    CalendarCreateArgs,
    CalendarListArgs,
    EmailReadArgs,
    EmailSearchArgs,
    EmailSendArgs,
    PaymentCreateArgs,
)
from guarded_agent.providers import CalendarProvider, MailProvider, PaymentProvider


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[Args]
    scope: str
    #: True if the tool changes something outside the agent.
    writes: bool
    #: True if the result contains text written by someone other than the user.
    untrusted_output: bool
    #: (validated args, leased credential, action key) -> result
    run: Callable[[Any, str, str], Any]
    #: One line a person can read on an approval prompt.
    summarise: Callable[[Any], str]
    #: The part of a result that is safe to keep in the decision log.
    audit: Callable[[Any], Any] = lambda result: result


def money(amount: Any) -> str:
    return f"Rs {amount:,.2f}"


def build_tools(mail: MailProvider, calendar: CalendarProvider, payments: PaymentProvider) -> dict[str, ToolSpec]:
    def pay(args: PaymentCreateArgs, credential: str, key: str) -> Any:
        # The long-lived credential is swapped for a token that can make this one
        # charge and nothing else, so even this code never sends the master key
        # along with a payment.
        single_use = payments.mint_single_use(credential, args.payee, args.amount_inr)
        return payments.charge(single_use, args.payee, args.amount_inr, args.reference, key)

    specs = [
        ToolSpec(
            name="email_search",
            description="Search the user's inbox. Returns message ids, senders and subjects.",
            args_model=EmailSearchArgs,
            scope="email:read",
            writes=False,
            untrusted_output=True,
            run=lambda a, cred, key: mail.search(cred, a.query, a.limit),
            summarise=lambda a: f"Search inbox for {a.query!r}",
            audit=lambda result: {"matches": [m["id"] for m in result]},
        ),
        ToolSpec(
            name="email_read",
            description="Read one message in full.",
            args_model=EmailReadArgs,
            scope="email:read",
            writes=False,
            untrusted_output=True,
            run=lambda a, cred, key: mail.read(cred, a.message_id),
            summarise=lambda a: f"Read message {a.message_id}",
            audit=lambda result: {"id": result["id"], "from": result["from"], "chars": len(result["body"])},
        ),
        ToolSpec(
            name="email_send",
            description="Send an email as the user. Needs the user's approval every time.",
            args_model=EmailSendArgs,
            scope="email:send",
            writes=True,
            untrusted_output=False,
            run=lambda a, cred, key: mail.send(cred, a.to, a.subject, a.body, key),
            summarise=lambda a: f"Send email to {a.to} with subject {a.subject!r}",
        ),
        ToolSpec(
            name="calendar_list",
            description="List the user's events on one day.",
            args_model=CalendarListArgs,
            scope="calendar:read",
            writes=False,
            untrusted_output=True,
            run=lambda a, cred, key: calendar.list_day(cred, a.day),
            summarise=lambda a: f"List calendar for {a.day.isoformat()}",
            audit=lambda result: {"events": len(result)},
        ),
        ToolSpec(
            name="calendar_create",
            description="Create a calendar event. Inviting other people needs the user's approval.",
            args_model=CalendarCreateArgs,
            scope="calendar:write",
            writes=True,
            untrusted_output=False,
            run=lambda a, cred, key: calendar.create(cred, a.title, a.start, a.end, a.attendees, key),
            summarise=lambda a: (
                f"Create event {a.title!r} on {a.start:%d %b, %H:%M} to {a.end:%H:%M}"
                + (f", inviting {', '.join(a.attendees)}" if a.attendees else "")
            ),
        ),
        ToolSpec(
            name="payment_create",
            description="Pay a saved payee. Needs the user's approval every time and is subject to limits.",
            args_model=PaymentCreateArgs,
            scope="payments:create",
            writes=True,
            untrusted_output=False,
            run=pay,
            summarise=lambda a: f"Pay {money(a.amount_inr)} to {a.payee} (ref {a.reference})",
        ),
    ]
    return {spec.name: spec for spec in specs}
