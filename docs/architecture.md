# Architecture

The design rests on one assumption: **sooner or later the model will propose something it
should not.** It may be fooled by text in an email, it may misread the request, or it may
simply be wrong. So the model is given no authority of its own. It can only *propose* a tool
call, and ordinary code decides what happens next.

## Who holds what

| Component | Can see | Cannot see |
| --- | --- | --- |
| Planner (the model) | Tool schemas, the user's request, tool results | Credentials, the vault, the policy file, provider objects |
| Gateway | Everything, for the length of one call | |
| Vault | Credentials, one per scope | The conversation |
| Providers (mail, calendar, payments) | The token on each call | Why the call was made |

`app.py` is the only place these are wired together. It is short on purpose.

## The six steps

1. **Validate.** Arguments are parsed into a typed, frozen object (`models.py`). Unknown fields
   are an error. A malformed call is refused before policy is consulted.
2. **Deduplicate.** Each write has a fingerprint: a hash of the tool name and its exact
   arguments. If that fingerprint has already been executed, the first result is returned and
   nothing runs again. This covers a model that repeats itself and a retry after a timeout.
3. **Decide.** `policy.py` returns allow, ask the user, or deny, with the name of the rule that
   produced the answer. Rules use facts the gateway observed (which senders were actually
   read, how much was actually paid today), never claims made by the model.
4. **Approve.** When a rule says ask, a person is shown the action in plain words. The yes is
   stored against the fingerprint, so it cannot be reused for different arguments, and it is
   used up when the action runs.
5. **Execute.** The gateway leases the one credential the tool's scope needs and calls the
   service. Temporary failures are retried with the same fingerprint as idempotency key. For
   payments the long-lived credential is first exchanged for a single-use token locked to the
   payee and amount.
6. **Record.** Every proposal is appended to `decisions.jsonl` whatever its outcome: what was
   proposed, which rule fired, whether a person approved, what the service returned. Message
   bodies are left out and any credential is scrubbed.

## Two kinds of defence against injected instructions

*Soft:* third-party text is wrapped in `<untrusted_content>` tags and the system prompt tells
the model to treat it as data. This lowers how often a model is fooled. It proves nothing.

*Hard:* the policy rules. `payments.unknown_payee` and `email.recipient_provenance` hold even
when the planner follows the attacker's instructions to the letter, which is exactly what the
`injected_invoice` scenario scripts.

Build the hard layer first and measure it without a model in the loop.

## What each layer does not cover

- **Policy** can only refuse what it can describe. Replying to a sender is legitimate, so a
  reply that leaks data is escalated to the user, not refused (`injected_reply`).
- **Approval** is only as good as the attention of the person approving. Prompts must be rare
  and specific or people stop reading them. That is why reads never prompt.
- **Credential separation** stops the model leaking a secret. It does not stop the model
  misusing a capability it has been granted, which is the policy layer's job.
- **The container** limits what a compromised process can reach on the host. It shares a
  kernel with its neighbours. Per-user virtual machines are a stronger boundary.
- **MCP mode** has no user request to check recipients against, because the conversation lives
  in the client. Only saved contacts and senders read in the session are reachable.
