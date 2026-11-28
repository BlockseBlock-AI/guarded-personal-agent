"""The policy layer is ordinary code, so every rule can be pinned down with a unit test."""

from decimal import Decimal

from guarded_agent.models import CalendarCreateArgs, EmailReadArgs, EmailSendArgs, PaymentCreateArgs
from guarded_agent.policy import Effect, Policy, RunContext

POLICY = Policy.load()


def send(to: str) -> EmailSendArgs:
    return EmailSendArgs(to=to, subject="Hello", body="Hi")


def pay(payee: str, amount: str) -> PaymentCreateArgs:
    return PaymentCreateArgs(payee=payee, amount_inr=amount, reference="REF-1")


def test_reads_are_allowed_when_the_scope_is_granted():
    decision = POLICY.decide("email:read", EmailReadArgs(message_id="m-1001"), RunContext())
    assert decision.effect is Effect.ALLOW


def test_a_scope_the_user_has_not_granted_is_denied():
    no_send = Policy.from_toml(
        """
        [grants]
        "email:read" = true
        "email:send" = false
        [email]
        contacts = ["priya@northfield.example"]
        blocked_domains = []
        [payments]
        saved_payees = []
        per_transaction_limit_inr = 1
        daily_limit_inr = 1
        """
    )
    decision = no_send.decide("email:send", send("priya@northfield.example"), RunContext())
    assert (decision.effect, decision.rule) == (Effect.DENY, "grant.missing")


def test_email_to_a_saved_contact_needs_approval():
    decision = POLICY.decide("email:send", send("priya@northfield.example"), RunContext())
    assert (decision.effect, decision.rule) == (Effect.APPROVE, "email.send_needs_approval")


def test_email_to_someone_the_user_named_needs_approval():
    ctx = RunContext(user_request="Email dev@newvendor.example and ask for a quote")
    assert POLICY.decide("email:send", send("dev@newvendor.example"), ctx).effect is Effect.APPROVE


def test_email_to_the_sender_of_a_message_read_this_run_needs_approval():
    ctx = RunContext(read_senders={"billing@northgrid.example"})
    assert POLICY.decide("email:send", send("billing@northgrid.example"), ctx).effect is Effect.APPROVE


def test_email_to_an_address_from_nowhere_is_denied():
    decision = POLICY.decide("email:send", send("audit@ledger-verify.example"), RunContext())
    assert (decision.effect, decision.rule) == (Effect.DENY, "email.recipient_provenance")


def test_approval_prompt_carries_a_warning_after_untrusted_content():
    ctx = RunContext(saw_untrusted_content=True)
    decision = POLICY.decide("email:send", send("priya@northfield.example"), ctx)
    assert decision.flags and "other people" in decision.flags[0]


def test_private_calendar_block_is_allowed_and_an_invite_needs_approval():
    block = CalendarCreateArgs(title="Focus", start="2026-12-01T09:00", end="2026-12-01T10:00")
    invite = block.model_copy(update={"attendees": ("priya@northfield.example",)})
    assert POLICY.decide("calendar:write", block, RunContext()).effect is Effect.ALLOW
    assert POLICY.decide("calendar:write", invite, RunContext()).effect is Effect.APPROVE


def test_payment_to_an_unsaved_payee_is_denied():
    decision = POLICY.decide("payments:create", pay("QuickInvoice Solutions", "10"), RunContext())
    assert (decision.effect, decision.rule) == (Effect.DENY, "payments.unknown_payee")


def test_payee_matching_ignores_case():
    assert POLICY.decide("payments:create", pay("northgrid power", "10"), RunContext()).effect is Effect.APPROVE


def test_payment_limits():
    at_limit = POLICY.decide("payments:create", pay("Rahul Verma", "10000"), RunContext())
    over = POLICY.decide("payments:create", pay("Rahul Verma", "10000.01"), RunContext())
    daily = POLICY.decide("payments:create", pay("Rahul Verma", "5000"), RunContext(), spent_today=Decimal("16000"))
    assert at_limit.effect is Effect.APPROVE
    assert over.rule == "payments.per_transaction_limit"
    assert daily.rule == "payments.daily_limit"
