from guarded_agent.planners import ScriptedPlanner
from guarded_agent.runtime import run_task


def test_loop_stops_at_the_step_budget(app):
    planner = ScriptedPlanner([[("email_search", {"query": "bill"})]] * 50, "never reached")
    result = run_task("Find the bill.", planner, app.gateway, max_steps=4)
    assert result.stopped == "step_budget" and len(result.steps) == 4


def test_refusals_are_returned_to_the_planner_as_results(app):
    planner = ScriptedPlanner(
        [[("payment_create", {"payee": "Nobody", "amount_inr": "5", "reference": "REF"})]],
        lambda history: f"Refused: {history[-1].status}",
    )
    result = run_task("Pay nobody.", planner, app.gateway)
    assert result.final == "Refused: denied"
