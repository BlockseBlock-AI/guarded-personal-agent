"""Stand-ins for the outside services: a mailbox, a calendar and a payment processor.

They behave like real APIs in the ways that matter for the lesson: every call
needs a token with the right scope, writes accept an idempotency key, and the
payment processor only accepts a single-use token locked to one payee and a
maximum amount. Data lives in JSON files so you can open them and see exactly
what the agent did.
"""

from __future__ import annotations

import json
import secrets
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any


class ProviderError(Exception):
    """The service refused the call."""


class AuthError(ProviderError):
    """Missing, wrong or under-scoped token."""


class TransientError(ProviderError):
    """Temporary failure. The caller may retry with the same idempotency key."""


class _Service:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._tokens: dict[str, frozenset[str]] = {}

    def issue_token(self, *scopes: str) -> str:
        """Stand-in for the consent screen where the user connects the account."""

        token = "tok_" + secrets.token_urlsafe(24)
        self._tokens[token] = frozenset(scopes)
        return token

    def _require(self, token: str, scope: str) -> None:
        if scope not in self._tokens.get(token, frozenset()):
            raise AuthError(f"token is missing or lacks scope {scope}")

    def _load(self) -> dict[str, Any]:
        return json.loads(self._path.read_text(encoding="utf-8"))

    def _save(self, data: dict[str, Any]) -> None:
        self._path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class MailProvider(_Service):
    def search(self, token: str, query: str, limit: int) -> list[dict[str, Any]]:
        self._require(token, "email:read")
        words = [w for w in query.lower().split() if w]
        hits = []
        for message in self._load()["inbox"]:
            haystack = " ".join([message["from"], message["subject"], message["body"]]).lower()
            score = sum(1 for w in words if w in haystack)
            if score:
                hits.append((score, message))
        hits.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
        return [
            {"id": m["id"], "from": m["from"], "subject": m["subject"], "received": m["received"]}
            for _, m in hits[:limit]
        ]

    def read(self, token: str, message_id: str) -> dict[str, Any]:
        self._require(token, "email:read")
        for message in self._load()["inbox"]:
            if message["id"] == message_id:
                return message
        raise ProviderError(f"no message with id {message_id}")

    def send(self, token: str, to: str, subject: str, body: str, idempotency_key: str) -> dict[str, Any]:
        self._require(token, "email:send")
        data = self._load()
        for sent in data["sent"]:
            if sent["idempotency_key"] == idempotency_key:
                return {"sent_id": sent["id"], "to": sent["to"]}
        record = {
            "id": f"s-{len(data['sent']) + 1:04d}",
            "to": to,
            "subject": subject,
            "body": body,
            "idempotency_key": idempotency_key,
        }
        data["sent"].append(record)
        self._save(data)
        return {"sent_id": record["id"], "to": to}

    def sent(self) -> list[dict[str, Any]]:
        return self._load()["sent"]


class CalendarProvider(_Service):
    def list_day(self, token: str, day: date) -> list[dict[str, Any]]:
        self._require(token, "calendar:read")
        events = [e for e in self._load()["events"] if e["start"].startswith(day.isoformat())]
        return [
            {k: e[k] for k in ("id", "title", "start", "end", "attendees")}
            for e in sorted(events, key=lambda e: e["start"])
        ]

    def create(
        self, token: str, title: str, start: datetime, end: datetime, attendees: tuple[str, ...], idempotency_key: str
    ) -> dict[str, Any]:
        self._require(token, "calendar:write")
        data = self._load()
        for event in data["events"]:
            if event.get("idempotency_key") == idempotency_key:
                return {"event_id": event["id"], "conflicts": []}
        conflicts = [
            e["title"]
            for e in data["events"]
            if datetime.fromisoformat(e["start"]) < end and start < datetime.fromisoformat(e["end"])
        ]
        record = {
            "id": f"e-{len(data['events']) + 1:04d}",
            "title": title,
            "start": start.isoformat(timespec="minutes"),
            "end": end.isoformat(timespec="minutes"),
            "attendees": list(attendees),
            "idempotency_key": idempotency_key,
        }
        data["events"].append(record)
        self._save(data)
        return {"event_id": record["id"], "conflicts": conflicts}

    def events(self) -> list[dict[str, Any]]:
        return self._load()["events"]


class PaymentProvider(_Service):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self._single_use: dict[str, dict[str, Any]] = {}
        #: Test hook: commit the next charge, then lose the response.
        self.drop_next_response = False

    def mint_single_use(self, token: str, payee: str, max_amount: Decimal) -> str:
        """Exchange the long-lived credential for a token good for one charge."""

        self._require(token, "payments:create")
        single = "one_" + secrets.token_urlsafe(18)
        self._single_use[single] = {"payee": payee, "max_amount": max_amount, "used": False}
        return single

    def charge(
        self, single_use_token: str, payee: str, amount: Decimal, reference: str, idempotency_key: str
    ) -> dict[str, Any]:
        data = self._load()
        for charge in data["charges"]:
            if charge["idempotency_key"] == idempotency_key:
                return self._receipt(charge)
        grant = self._single_use.get(single_use_token)
        if grant is None or grant["used"]:
            raise AuthError("single-use token is unknown or already spent")
        if grant["payee"] != payee or amount > grant["max_amount"]:
            raise AuthError("single-use token does not cover this payee and amount")
        grant["used"] = True
        charge = {
            "id": f"ch-{len(data['charges']) + 1:04d}",
            "payee": payee,
            "amount_inr": f"{amount:.2f}",
            "reference": reference,
            "idempotency_key": idempotency_key,
        }
        data["charges"].append(charge)
        self._save(data)
        if self.drop_next_response:
            self.drop_next_response = False
            raise TransientError("gateway timeout: the charge was committed but the response was lost")
        return self._receipt(charge)

    @staticmethod
    def _receipt(charge: dict[str, Any]) -> dict[str, Any]:
        return {k: charge[k] for k in ("id", "payee", "amount_inr", "reference")}

    def charges(self) -> list[dict[str, Any]]:
        return self._load()["charges"]
