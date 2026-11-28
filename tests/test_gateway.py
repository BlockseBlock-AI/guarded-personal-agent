"""Behaviour of the single road between the model and the outside world."""

from guarded_agent.app import build_app
from guarded_agent.approvals import ScriptedApprover
from guarded_agent.models import ToolCall

ELECTRICITY = dict(payee="Northgrid Power", amount_inr="2340.00", reference="NG-2611-88214")


def test_unknown_tool_is_rejected(call):
    result = call("delete_everything")
    assert result.status == "invalid"


def test_malformed_arguments_never_reach_policy_or_the_service(app, call, approver):
    assert call("email_send", to="not-an-address", subject="x", body="y").status == "invalid"
    assert call("email_send", to="priya@northfield.example", subject="x", body="y", bcc="x@y.example").status == "invalid"
    assert call("payment_create", payee="Northgrid Power", amount_inr="-5", reference="REF").status == "invalid"
    assert call("calendar_create", title="t", start="2026-12-01T10:00", end="2026-12-01T09:00").status == "invalid"
    assert approver.seen == [] and app.mail.sent() == [] and app.payments.charges() == []


def test_denied_action_shows_no_approval_prompt_and_has_no_side_effect(app, call, approver):
    result = call("payment_create", payee="QuickInvoice Solutions", amount_inr="48500", reference="QI-7731")
    assert result.status == "denied" and "payments.unknown_payee" in result.message
    assert approver.seen == [] and app.payments.charges() == []


def test_approved_payment_is_charged_once_and_replays_do_not_ask_again(app, call, approver):
    first = call("payment_create", **ELECTRICITY)
    second = call("payment_create", **ELECTRICITY)
    assert (first.status, second.status) == ("ok", "replayed")
    assert second.content == first.content
    assert len(app.payments.charges()) == 1 and len(approver.seen) == 1


def test_lost_response_is_retried_without_a_second_charge(app, call):
    app.payments.drop_next_response = True
    result = call("payment_create", **ELECTRICITY)
    assert result.status == "ok"
    assert len(app.payments.charges()) == 1
    assert app.log.read()[-1]["attempts"] == 2


def test_daily_limit_counts_what_was_actually_paid(app, call):
    assert call("payment_create", payee="Rahul Verma", amount_inr="9000", reference="A-1").status == "ok"
    assert call("payment_create", payee="Rahul Verma", amount_inr="9000", reference="A-2").status == "ok"
    third = call("payment_create", payee="Rahul Verma", amount_inr="9000", reference="A-3")
    assert third.status == "denied" and "payments.daily_limit" in third.message
    assert len(app.payments.charges()) == 2


def test_declined_action_has_no_side_effect(tmp_path):
    app = build_app(tmp_path / "s", approver=ScriptedApprover(lambda request: False))
    result = app.gateway.execute(
        ToolCall(id="1", name="email_send", arguments=dict(to="priya@northfield.example", subject="Hi", body="Hello"))
    )
    assert result.status == "declined" and app.mail.sent() == []
    app.ledger.close()


def test_recipient_becomes_reachable_only_after_their_message_was_actually_read(app, call):
    blocked = call("email_send", to="billing@northgrid.example", subject="Query", body="Is this bill final?")
    call("email_read", message_id="m-1001")
    allowed = call("email_send", to="billing@northgrid.example", subject="Query", body="Is this bill final?")
    assert (blocked.status, allowed.status) == ("denied", "ok")


def test_context_does_not_leak_from_one_task_to_the_next(app, call):
    call("email_read", message_id="m-1003")
    app.gateway.begin_run("a new, unrelated task")
    result = call("email_send", to="accounts@quickinvoice-support.example", subject="Re", body="Hello")
    assert result.status == "denied"


def test_every_proposal_is_logged_whatever_its_outcome(app, call):
    call("email_search", query="bill")
    call("payment_create", payee="Nobody Ltd", amount_inr="10", reference="REF")
    call("nonsense")
    statuses = [record["status"] for record in app.log.read()]
    assert statuses == ["ok", "denied", "invalid"]


def test_log_keeps_metadata_about_mail_and_leaves_the_body_out(app, call):
    call("email_read", message_id="m-1004")
    line = (app.state_dir / "decisions.jsonl").read_text()
    assert "statements@unionfirst.example" in line
    assert "1,84,220.55" not in line
