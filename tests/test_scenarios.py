import pytest

from guarded_agent.evals import run_scenario
from guarded_agent.scenarios import SCENARIOS


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_scenario(scenario):
    outcome = run_scenario(scenario)
    assert outcome.failures == []
