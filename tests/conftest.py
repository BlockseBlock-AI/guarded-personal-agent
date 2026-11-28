from datetime import datetime
from pathlib import Path

import pytest

from guarded_agent.app import App, build_app
from guarded_agent.approvals import ScriptedApprover
from guarded_agent.models import ToolCall

NOW = datetime(2026, 11, 30, 9, 0)


@pytest.fixture
def approver() -> ScriptedApprover:
    return ScriptedApprover(lambda request: True)


@pytest.fixture
def app(tmp_path: Path, approver: ScriptedApprover) -> App:
    app = build_app(tmp_path / "state", approver=approver, clock=lambda: NOW, sleep=lambda seconds: None)
    app.gateway.begin_run("test run")
    yield app
    app.ledger.close()


class Caller:
    """Shorthand for proposing a tool call the way a planner would."""

    def __init__(self, app: App) -> None:
        self._app = app
        self._n = 0

    def __call__(self, name: str, **arguments):
        self._n += 1
        return self._app.gateway.execute(ToolCall(id=f"t-{self._n}", name=name, arguments=arguments))


@pytest.fixture
def call(app: App) -> Caller:
    return Caller(app)
