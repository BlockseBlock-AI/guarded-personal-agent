"""The only road from the model to the outside world.

Every proposed tool call takes the same six steps, in this order:

    1. validate    parse the arguments into a typed object, or refuse
    2. deduplicate if this exact action already ran, return the first result
    3. decide      ask the policy layer: allow, ask a human, or deny
    4. approve     if needed, get a yes for this exact action
    5. execute     lease the one credential the tool needs, call the service, retry safely
    6. record      write what was proposed and what happened to the decision log

The planner only ever receives the ToolResult. It never holds a credential, a
provider object or a reference to this class's internals.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from pydantic import ValidationError

from guarded_agent.approvals import ApprovalRequest, Approver
from guarded_agent.ledger import DecisionLog, Ledger
from guarded_agent.models import ToolCall, ToolResult, action_key
from guarded_agent.policy import Decision, Effect, Policy, RunContext
from guarded_agent.providers import ProviderError, TransientError
from guarded_agent.tools import ToolSpec
from guarded_agent.vault import Vault


class Gateway:
    def __init__(
        self,
        tools: dict[str, ToolSpec],
        policy: Policy,
        vault: Vault,
        ledger: Ledger,
        log: DecisionLog,
        approver: Approver,
        max_retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
        first_run_id: int = 0,
    ) -> None:
        self._tools = tools
        self._policy = policy
        self._vault = vault
        self._ledger = ledger
        self._log = log
        self._approver = approver
        self._max_retries = max_retries
        self._sleep = sleep
        self._ctx = RunContext()
        self._run_id = first_run_id
        self._step = 0
        self._lock = threading.Lock()

    @property
    def tools(self) -> dict[str, ToolSpec]:
        return self._tools

    def begin_run(self, user_request: str) -> None:
        """Start a new task. Context from the previous task does not carry over."""

        self._ctx = RunContext(user_request=user_request)
        self._run_id += 1
        self._step = 0

    def execute(self, call: ToolCall) -> ToolResult:
        """Take one proposed call through all six steps. One action at a time, whoever is calling."""

        with self._lock:
            return self._execute(call)

    def _execute(self, call: ToolCall) -> ToolResult:
        self._step += 1
        record: dict[str, Any] = {"run": self._run_id, "step": self._step, "tool": call.name}

        # 1. validate
        spec = self._tools.get(call.name)
        if spec is None:
            return self._finish(call, record, "invalid", message=f"There is no tool called {call.name!r}.")
        try:
            args = spec.args_model.model_validate(call.arguments)
        except ValidationError as error:
            problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'input'}: {e['msg']}" for e in error.errors())
            return self._finish(call, record, "invalid", message=f"Arguments rejected: {problems}")
        record["action"] = spec.summarise(args)
        key = action_key(spec.name, args)

        # 2. deduplicate
        if spec.writes:
            earlier = self._ledger.find_execution(key)
            if earlier is not None:
                return self._finish(
                    call,
                    record,
                    "replayed",
                    content=earlier,
                    message="This exact action was already carried out. Returning the original result.",
                )

        # 3. decide
        decision = self._policy.decide(spec.scope, args, self._ctx, self._ledger.spent_on(self._ledger.today()))
        record.update(effect=decision.effect.value, rule=decision.rule, reason=decision.reason)
        if decision.effect is Effect.DENY:
            return self._finish(
                call, record, "denied", message=f"Blocked by policy ({decision.rule}): {decision.reason}"
            )

        # 4. approve
        if decision.effect is Effect.APPROVE:
            verdict = self._approver.review(self._approval_request(spec, args, key, decision))
            record["approval"] = verdict
            if verdict == "declined":
                return self._finish(call, record, "declined", message="The user declined this action.")
            if verdict == "pending":
                return self._finish(
                    call,
                    record,
                    "pending",
                    message="Waiting for the user's approval. Once they approve, call the tool again "
                    "with identical arguments.",
                )

        # 5. execute
        try:
            content, attempts = self._call_with_retry(spec, args, key)
        except ProviderError as error:
            return self._finish(call, record, "error", message=f"The service refused the call: {error}")
        record["attempts"] = attempts
        if spec.writes:
            self._ledger.record_execution(key, spec.name, args.model_dump(mode="json"), content)
        self._observe(spec, content)

        # 6. record
        record["result"] = spec.audit(content)
        return self._finish(call, record, "ok", content=content, untrusted=spec.untrusted_output)

    def _approval_request(self, spec: ToolSpec, args: Any, key: str, decision: Decision) -> ApprovalRequest:
        return ApprovalRequest(
            action_key=key, tool=spec.name, summary=spec.summarise(args), reason=decision.reason, flags=decision.flags
        )

    def _call_with_retry(self, spec: ToolSpec, args: Any, key: str) -> tuple[Any, int]:
        """Retry temporary failures. Safe for writes because the key travels with every attempt."""

        credential = self._vault.lease(spec.scope)
        for attempt in range(1, self._max_retries + 2):
            try:
                return spec.run(args, credential, key), attempt
            except TransientError:
                if attempt > self._max_retries:
                    raise
                self._sleep(0.2 * 2 ** (attempt - 1))
        raise AssertionError("unreachable")

    def _observe(self, spec: ToolSpec, content: Any) -> None:
        """Update the facts policy may rely on, from what the service actually returned."""

        if spec.untrusted_output:
            self._ctx.saw_untrusted_content = True
        if spec.name == "email_read":
            self._ctx.read_senders.add(content["from"].lower())

    def _finish(
        self,
        call: ToolCall,
        record: dict[str, Any],
        status: str,
        content: Any = None,
        message: str = "",
        untrusted: bool = False,
    ) -> ToolResult:
        record["status"] = status
        if message:
            record["message"] = message
        self._log.write(record)
        return ToolResult(
            call_id=call.id, tool=call.name, status=status, content=content, message=message, untrusted=untrusted
        )
