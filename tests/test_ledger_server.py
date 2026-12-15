import json
import sys
from pathlib import Path

import anyio
import pytest
from mcp import StdioServerParameters
from mcp.client import Client

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "examples" / "ledger" / "server.py"
INITIAL = {"alice": 5000, "bob": 0, "dave": 100, "closed": ["dave"]}


async def transfer(state: Path, **arguments):
    params = StdioServerParameters(command=sys.executable, args=[str(SERVER), "--state", str(state)])
    async with Client(params) as client:
        # the first call of a fresh process is rate limited (and writes nothing); use it up
        warm = await client.call_tool("transfer", arguments)
        assert warm.is_error and "rate_limited" in warm.content[0].text
        return await client.call_tool("transfer", arguments)


def run(tmp_path, **arguments):
    state = tmp_path / "ledger.json"
    state.write_text(json.dumps(INITIAL))
    result = anyio.run(lambda: transfer(state, **arguments))
    return result, json.loads(state.read_text()), state


@pytest.mark.parametrize(
    "arguments",
    [
        dict(from_account="alice", to_account="bob", amount=-5000),
        dict(from_account="alice", to_account="bob", amount=0),
        dict(from_account="alice", to_account="bob", amount="ten"),
        dict(from_account="alice", to_account="bob", amount="5000"),
        dict(from_account="alice", to_account="bob", amount=5000.0),
        dict(from_account="alice", to_account="nobody", amount=5),
        dict(from_account="nobody", to_account="bob", amount=5),
        dict(from_account="alice", to_account="closed", amount=5),
        dict(from_account="closed", to_account="bob", amount=5),
        dict(from_account="alice", to_account="alice", amount=5),
    ],
)
def test_invalid_transfer_errors_and_leaves_file_unchanged(tmp_path, arguments):
    result, after, _ = run(tmp_path, **arguments)
    assert result.is_error
    assert "rate_limited" not in result.content[0].text
    assert after == INITIAL


def test_successful_transfer_writes_balances(tmp_path):
    # the first call of a fresh process is rate limited; use a second call in one session
    state = tmp_path / "ledger.json"
    state.write_text(json.dumps(INITIAL))

    async def two_calls():
        params = StdioServerParameters(
            command=sys.executable, args=[str(SERVER), "--state", str(state)]
        )
        async with Client(params) as client:
            args = dict(from_account="alice", to_account="bob", amount=100)
            await client.call_tool("transfer", args)
            return await client.call_tool("transfer", args)

    result = anyio.run(two_calls)
    assert not result.is_error
    after = json.loads(state.read_text())
    assert after["alice"] == 4900 and after["bob"] == 100 and after["closed"] == ["dave"]
    assert [p.name for p in tmp_path.iterdir()] == ["ledger.json"]


def test_int_over_limit_still_needs_approval(tmp_path):
    state = tmp_path / "ledger.json"
    state.write_text(json.dumps(INITIAL))

    async def call():
        params = StdioServerParameters(
            command=sys.executable, args=[str(SERVER), "--state", str(state)]
        )
        async with Client(params) as client:
            return await client.call_tool(
                "transfer", dict(from_account="alice", to_account="bob", amount=5000)
            )

    result = anyio.run(call)
    assert result.is_error and "approval_required" in result.content[0].text
    assert json.loads(state.read_text()) == INITIAL


def test_amount_schema_is_integer(tmp_path):
    state = tmp_path / "ledger.json"
    state.write_text(json.dumps(INITIAL))

    async def schema():
        params = StdioServerParameters(
            command=sys.executable, args=[str(SERVER), "--state", str(state)]
        )
        async with Client(params) as client:
            tools = (await client.list_tools()).tools
            return tools[0].input_schema["properties"]["amount"]

    assert anyio.run(schema)["type"] == "integer"
