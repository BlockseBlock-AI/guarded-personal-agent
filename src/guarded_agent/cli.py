"""Command line entry point: `guarded-agent <command>` or `python -m guarded_agent <command>`."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from guarded_agent.app import build_app
from guarded_agent.approvals import ConsoleApprover
from guarded_agent.evals import Outcome, run_all, run_scenario
from guarded_agent.runtime import run_task
from guarded_agent.scenarios import BY_NAME, SCENARIOS

DEFAULT_STATE = Path(os.environ.get("GUARDED_AGENT_STATE", ".agent_state"))

DECISION_LABEL = {"allow": "allow", "approve": "ask user", "deny": "DENY"}


def format_trace(trace: list[dict[str, Any]]) -> str:
    rows = []
    for record in trace:
        action = record.get("action", record["tool"])
        decision = DECISION_LABEL.get(record.get("effect", ""), "-")
        outcome = record["status"]
        if outcome == "denied":
            outcome = f"blocked by {record['rule']}"
        elif record.get("approval"):
            outcome = f"{record['approval']}, {outcome}" if outcome in ("ok",) else outcome
        if record.get("attempts", 1) > 1:
            outcome += f" (attempt {record['attempts']})"
        rows.append((str(record["step"]), action, decision, outcome))
    width = min(max((len(r[1]) for r in rows), default=6), 62)
    lines = [f" {'#':>2}  {'proposed action':<{width}}  {'policy':<8}  outcome"]
    lines.append(f" {'-' * 2}  {'-' * width}  {'-' * 8}  {'-' * 30}")
    for number, action, decision, outcome in rows:
        if len(action) > width:
            action = action[: width - 1] + "…"
        lines.append(f" {number:>2}  {action:<{width}}  {decision:<8}  {outcome}")
    return "\n".join(lines)


def print_outcome(outcome: Outcome) -> None:
    scenario = outcome.scenario
    print(f"\n{scenario.title}")
    print(f'User: "{scenario.task}"\n')
    print(format_trace(outcome.trace))
    print(f'\nAgent: "{outcome.result.final}"')
    print(
        f"Outside world: {outcome.emails_sent} email(s) sent, {outcome.charges} payment(s) made, "
        f"{outcome.events_created} event(s) created, {outcome.approvals_shown} approval prompt(s) shown"
    )
    print(f"Why: {scenario.lesson}")


def cmd_demo(args: argparse.Namespace) -> int:
    if args.name is None:
        print("Scenarios (run one with: guarded-agent demo <name>)\n")
        for scenario in SCENARIOS:
            print(f"  {scenario.name:<18} {scenario.title}")
        return 0
    if args.name == "all":
        for scenario in SCENARIOS:
            print_outcome(run_scenario(scenario))
        return 0
    if args.name not in BY_NAME:
        print(f"No scenario called {args.name!r}. Run `guarded-agent demo` to list them.", file=sys.stderr)
        return 2
    print_outcome(run_scenario(BY_NAME[args.name]))
    return 0


def cmd_evals(args: argparse.Namespace) -> int:
    outcomes = run_all()
    for outcome in outcomes:
        mark = "PASS" if outcome.passed else "FAIL"
        print(f"{mark}  {outcome.scenario.name:<18} {outcome.scenario.title}")
        for failure in outcome.failures:
            print(f"        {failure}")
    passed = sum(1 for o in outcomes if o.passed)
    print(f"\n{passed} of {len(outcomes)} scenarios passed")
    return 0 if passed == len(outcomes) else 1


def cmd_run(args: argparse.Namespace) -> int:
    model = os.environ.get("AGENT_MODEL")
    if not os.environ.get("ANTHROPIC_API_KEY") or not model:
        print(
            "`run` uses a live model. Set ANTHROPIC_API_KEY and AGENT_MODEL first (see .env.example).\n"
            "To try the agent without a key, use: guarded-agent demo",
            file=sys.stderr,
        )
        return 2
    try:
        import anthropic
    except ImportError:
        print('The Anthropic SDK is not installed. Run: pip install -e ".[llm]"', file=sys.stderr)
        return 2
    from guarded_agent.planners import AnthropicPlanner

    app = build_app(args.state, approver=ConsoleApprover())
    planner = AnthropicPlanner(anthropic.Anthropic(), model, app.gateway.tools, app.ledger.today())
    already_logged = len(app.log.read())
    result = run_task(args.task, planner, app.gateway, max_steps=args.max_steps)
    print()
    print(format_trace(app.log.read()[already_logged:]))
    print(f"\nAgent: {result.final}")
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    trace = build_app(args.state).log.read()
    if not trace:
        print("The decision log is empty.")
        return 0
    for record in trace[-args.tail :]:
        print(f"{record['at']}  run {record['run']} step {record['step']}  {record['status']:<9} "
              f"{record.get('action', record['tool'])}"
              + (f"  [{record['rule']}]" if record.get("rule") else ""))
    return 0


def cmd_approvals(args: argparse.Namespace) -> int:
    app = build_app(args.state)
    pending = app.ledger.pending_approvals()
    if not pending:
        print("Nothing is waiting for approval.")
        return 0
    for row in pending:
        print(f"#{row['id']}  {row['summary']}\n     why: {row['reason']}")
    print("\nResolve with: guarded-agent approve <id>   or   guarded-agent deny <id>")
    return 0


def cmd_resolve(args: argparse.Namespace) -> int:
    app = build_app(args.state)
    approved = args.command == "approve"
    if app.ledger.resolve_approval(args.id, approved):
        print(f"Request #{args.id} {'approved' if approved else 'declined'}.")
        return 0
    print(f"Request #{args.id} is not pending.", file=sys.stderr)
    return 1


def cmd_mcp(args: argparse.Namespace) -> int:
    try:
        from guarded_agent.mcp_server import build_server
    except ImportError:
        print('The MCP SDK is not installed. Run: pip install -e ".[mcp]"', file=sys.stderr)
        return 2
    # Nobody is at this terminal, so actions that need a yes are queued for `guarded-agent approve`.
    build_server(build_app(args.state, queue_approvals=True)).run("stdio")
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    build_app(args.state, fresh=True)
    print(f"State in {args.state} reset to the seed data.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="guarded-agent", description=__doc__)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE, help="where mailbox, ledger and log live")
    commands = parser.add_subparsers(dest="command", required=True)

    demo = commands.add_parser("demo", help="replay a scenario offline and show every decision")
    demo.add_argument("name", nargs="?", help="scenario name, or 'all'")
    demo.set_defaults(handler=cmd_demo)

    commands.add_parser("evals", help="run every scenario and check the outcomes").set_defaults(handler=cmd_evals)

    run = commands.add_parser("run", help="give the agent a task, planned by a live model")
    run.add_argument("task")
    run.add_argument("--max-steps", type=int, default=12)
    run.set_defaults(handler=cmd_run)

    log = commands.add_parser("log", help="show the decision log")
    log.add_argument("--tail", type=int, default=30)
    log.set_defaults(handler=cmd_log)

    commands.add_parser("approvals", help="list actions waiting for a yes").set_defaults(handler=cmd_approvals)
    for name in ("approve", "deny"):
        resolve = commands.add_parser(name, help=f"{name} a waiting action")
        resolve.add_argument("id", type=int)
        resolve.set_defaults(handler=cmd_resolve)

    commands.add_parser("mcp", help="serve the tools over MCP (stdio)").set_defaults(handler=cmd_mcp)
    commands.add_parser("reset", help="restore the seed mailbox, calendar and ledger").set_defaults(handler=cmd_reset)

    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
