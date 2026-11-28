"""Credential store that sits outside the agent's runtime.

The planner is never handed a reference to this object. Only the gateway can
lease a credential, and only for the one scope a tool declares. That is the
whole point: a model that has been talked into misbehaving has nothing to leak.
"""

from __future__ import annotations


class Vault:
    def __init__(self) -> None:
        self._by_scope: dict[str, str] = {}

    def store(self, scope: str, credential: str) -> None:
        self._by_scope[scope] = credential

    def lease(self, scope: str) -> str:
        try:
            return self._by_scope[scope]
        except KeyError:
            raise KeyError(f"no credential stored for scope {scope!r}") from None

    def secret_values(self) -> frozenset[str]:
        """Every secret currently held. Used to scrub logs and by the tests."""

        return frozenset(self._by_scope.values())
