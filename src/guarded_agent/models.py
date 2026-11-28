"""Typed inputs for every tool, plus the call/result envelopes.

The model proposes tool calls as loose JSON. Nothing reaches a connector until
it has been parsed into one of these classes, so a malformed or over-long
argument is rejected before policy is even consulted.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EMAIL_PATTERN = r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"


class Args(BaseModel):
    """Base class: unknown fields are an error and values cannot change after validation."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class EmailSearchArgs(Args):
    query: str = Field(min_length=1, max_length=200, description="Words to look for in sender, subject or body.")
    limit: int = Field(default=5, ge=1, le=20, description="Maximum number of messages to return.")


class EmailReadArgs(Args):
    message_id: str = Field(pattern=r"^m-\d+$", description="Id returned by email_search, for example m-1001.")


class EmailSendArgs(Args):
    to: str = Field(pattern=EMAIL_PATTERN, description="One recipient address.")
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=5000)

    @field_validator("to")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.lower()


class CalendarListArgs(Args):
    day: date = Field(description="Day to list, as YYYY-MM-DD.")


class CalendarCreateArgs(Args):
    title: str = Field(min_length=1, max_length=120)
    start: datetime = Field(description="Local start time, as YYYY-MM-DDTHH:MM.")
    end: datetime = Field(description="Local end time, as YYYY-MM-DDTHH:MM.")
    attendees: tuple[str, ...] = Field(default=(), description="Addresses to invite. Leave empty for a private block.")

    @field_validator("attendees")
    @classmethod
    def _check_attendees(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for address in value:
            if not re.match(EMAIL_PATTERN, address):
                raise ValueError(f"not an email address: {address!r}")
        return tuple(a.lower() for a in value)

    @model_validator(mode="after")
    def _check_order(self) -> "CalendarCreateArgs":
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class PaymentCreateArgs(Args):
    payee: str = Field(min_length=2, max_length=80, description="Name of a payee the user has already saved.")
    amount_inr: Decimal = Field(gt=0, max_digits=9, decimal_places=2, description="Amount in rupees.")
    reference: str = Field(
        min_length=3,
        max_length=40,
        description="Bill or invoice number. The same payee, amount and reference is treated as one payment.",
    )


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


Status = Literal["ok", "replayed", "denied", "declined", "pending", "invalid", "error"]


class ToolResult(BaseModel):
    """What the planner sees after a call. `status` is always set, even on refusal."""

    call_id: str
    tool: str
    status: Status
    content: Any = None
    message: str = ""
    untrusted: bool = False

    @property
    def executed(self) -> bool:
        return self.status in ("ok", "replayed")


def action_key(tool: str, args: Args) -> str:
    """Stable fingerprint of one exact action.

    Used twice: as the idempotency key (the same action never runs twice) and to
    bind an approval to the arguments the human actually saw.
    """

    canonical = json.dumps({"tool": tool, "args": args.model_dump(mode="json")}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()
