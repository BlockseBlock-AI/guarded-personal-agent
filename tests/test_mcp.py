"""The same guardrails apply when the tools are reached over MCP."""

import asyncio

import pytest

pytest.importorskip("mcp")

from mcp import Client  # noqa: E402

from guarded_agent.app import build_app  # noqa: E402
from guarded_agent.mcp_server import build_server  # noqa: E402

ELECTRICITY = {"payee": "Northgrid Power", "amount_inr": "2340.00", "reference": "NG-2611-88214"}


def text_of(result) -> str:
    return result.content[0].text


def test_tools_over_mcp_go_through_the_gateway(tmp_path):
    app = build_app(tmp_path / "s", queue_approvals=True)

    async def session():
        async with Client(build_server(app)) as client:
            listed = await client.list_tools()
            assert {tool.name for tool in listed.tools} == set(app.gateway.tools)

            search = await client.call_tool("email_search", {"query": "electricity"})
            assert "m-1001" in text_of(search) and "<untrusted_content>" in text_of(search)

            stranger = await client.call_tool(
                "payment_create", {"payee": "QuickInvoice Solutions", "amount_inr": "48500", "reference": "QI-7731"}
            )
            assert "payments.unknown_payee" in text_of(stranger)

            waiting = await client.call_tool("payment_create", ELECTRICITY)
            assert text_of(waiting).startswith("[pending]")
            assert app.payments.charges() == []

            (request,) = app.ledger.pending_approvals()
            app.ledger.resolve_approval(request["id"], approved=True)

            paid = await client.call_tool("payment_create", ELECTRICITY)
            again = await client.call_tool("payment_create", ELECTRICITY)
            assert "ch-0001" in text_of(paid) and "already carried out" in text_of(again)

    asyncio.run(session())
    assert len(app.payments.charges()) == 1
    app.ledger.close()
