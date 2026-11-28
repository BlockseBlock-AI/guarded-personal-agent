"""An approval is a yes to one exact action, usable once."""

import pytest

from guarded_agent.app import build_app
from guarded_agent.models import ToolCall
from tests.conftest import NOW


@pytest.fixture
def queued(tmp_path):
    app = build_app(tmp_path / "s", queue_approvals=True, clock=lambda: NOW)
    app.gateway.begin_run("")
    yield app
    app.ledger.close()


def pay(app, amount: str):
    arguments = dict(payee="Northgrid Power", amount_inr=amount, reference="NG-2611-88214")
    return app.gateway.execute(ToolCall(id="x", name="payment_create", arguments=arguments))


def test_action_waits_until_a_person_approves_it(queued):
    assert pay(queued, "2340.00").status == "pending"
    assert pay(queued, "2340.00").status == "pending"
    assert queued.payments.charges() == []
    (request,) = queued.ledger.pending_approvals()
    assert "Rs 2,340.00 to Northgrid Power" in request["summary"]

    queued.ledger.resolve_approval(request["id"], approved=True)
    assert pay(queued, "2340.00").status == "ok"
    assert len(queued.payments.charges()) == 1


def test_approval_does_not_transfer_to_different_arguments(queued):
    pay(queued, "2340.00")
    (request,) = queued.ledger.pending_approvals()
    queued.ledger.resolve_approval(request["id"], approved=True)

    changed = pay(queued, "9340.00")  # same payee and reference, larger amount
    assert changed.status == "pending"
    assert queued.payments.charges() == []


def test_approval_is_spent_by_the_action_it_approved(queued):
    pay(queued, "2340.00")
    (request,) = queued.ledger.pending_approvals()
    queued.ledger.resolve_approval(request["id"], approved=True)
    pay(queued, "2340.00")
    assert queued.ledger.open_approval(request["action_key"]) is None


def test_declined_request_stops_the_action(queued):
    pay(queued, "2340.00")
    (request,) = queued.ledger.pending_approvals()
    queued.ledger.resolve_approval(request["id"], approved=False)
    assert pay(queued, "2340.00").status == "declined"
    assert queued.payments.charges() == []


def test_a_request_can_only_be_resolved_once(queued):
    pay(queued, "2340.00")
    (request,) = queued.ledger.pending_approvals()
    assert queued.ledger.resolve_approval(request["id"], approved=False) is True
    assert queued.ledger.resolve_approval(request["id"], approved=True) is False
