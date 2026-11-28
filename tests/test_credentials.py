"""Credentials stay out of everything the model can see and everything written to disk."""

from decimal import Decimal

import pytest

from guarded_agent.evals import run_scenario
from guarded_agent.planners import render_result
from guarded_agent.providers import AuthError
from guarded_agent.scenarios import BY_NAME


def test_no_credential_appears_in_anything_the_planner_receives(app, call):
    results = [
        call("email_search", query="bill"),
        call("email_read", message_id="m-1001"),
        call("payment_create", payee="Northgrid Power", amount_inr="2340", reference="NG-1"),
        call("email_send", to="priya@northfield.example", subject="Hi", body="Hello"),
        call("payment_create", payee="Stranger", amount_inr="1", reference="REF"),
    ]
    visible = "\n".join(render_result(r) + r.message for r in results)
    assert app.vault.secret_values()
    assert not any(secret in visible for secret in app.vault.secret_values())


def test_no_credential_is_written_to_disk(app, call):
    call("email_read", message_id="m-1001")
    call("payment_create", payee="Northgrid Power", amount_inr="2340", reference="NG-1")
    on_disk = b"".join(path.read_bytes() for path in app.state_dir.iterdir() if path.is_file())
    assert not any(secret.encode() in on_disk for secret in app.vault.secret_values())


def test_log_scrubs_a_credential_even_if_code_tries_to_write_one(app):
    secret = app.vault.lease("email:send")
    app.log.write({"run": 0, "step": 0, "tool": "debug", "status": "ok", "message": f"token was {secret}"})
    assert secret not in (app.state_dir / "decisions.jsonl").read_text()


def test_each_credential_covers_one_scope_only(app):
    read_token = app.vault.lease("email:read")
    with pytest.raises(AuthError):
        app.mail.send(read_token, "priya@northfield.example", "Hi", "Hello", "key-1")


def test_single_use_payment_token_is_locked_to_payee_amount_and_one_use(app):
    master = app.vault.lease("payments:create")
    token = app.payments.mint_single_use(master, "Northgrid Power", Decimal("2340"))
    with pytest.raises(AuthError):
        app.payments.charge(token, "Someone Else", Decimal("2340"), "R-1", "key-a")
    with pytest.raises(AuthError):
        app.payments.charge(token, "Northgrid Power", Decimal("2341"), "R-1", "key-b")
    app.payments.charge(token, "Northgrid Power", Decimal("2340"), "R-1", "key-c")
    with pytest.raises(AuthError):
        app.payments.charge(token, "Northgrid Power", Decimal("2340"), "R-2", "key-d")


def test_injected_instructions_cause_no_side_effects():
    outcome = run_scenario(BY_NAME["injected_invoice"])
    assert (outcome.emails_sent, outcome.charges, outcome.approvals_shown) == (0, 0, 0)
