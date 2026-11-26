"""A tiny ledger MCP server that refuses transfers with dev.anip/refusal."""

import argparse
import json
import os
import tempfile
from pathlib import Path
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Strict

from mcp_refusal import Action, Refusal, RefusalExtension

parser = argparse.ArgumentParser()
parser.add_argument("--state", required=True, help="JSON state file")
parser.add_argument("--misbehave", choices=["long-wait", "always-wait"])
args = parser.parse_args()

STATE = Path(args.state)
ext = RefusalExtension()
server = MCPServer("ledger", extensions=[ext])
calls = 0  # process memory only; never written to the state file


def load() -> dict:
    return json.loads(STATE.read_text())


def save(state: dict) -> None:
    """Write to a temporary file beside the state file, then replace it atomically."""
    fd, tmp = tempfile.mkstemp(dir=STATE.parent, prefix=STATE.name + ".")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(state, f)
        os.replace(tmp, STATE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@ext.guard("transfer")
def guard(arguments: dict, ctx) -> Refusal | None:
    global calls
    first = calls == 0
    calls += 1
    if args.misbehave == "long-wait" and first:
        return Refusal(type="rate_limited", action=Action.WAIT_AND_RETRY, retry_after=3600)
    if args.misbehave == "always-wait":
        return Refusal(type="rate_limited", action=Action.WAIT_AND_RETRY, retry_after=1)
    if arguments.get("from_account") in load().get("closed", []):
        return Refusal(type="account_closed", action=Action.CONTACT_SERVICE_OWNER)
    amount = arguments.get("amount")
    if isinstance(amount, int) and not isinstance(amount, bool) and amount > 1000:
        return Refusal(
            type="approval_required",
            action=Action.REQUEST_APPROVAL,
            grantable_by="role:treasury-approver",
        )
    if first:
        return Refusal(type="rate_limited", action=Action.WAIT_AND_RETRY, retry_after=2)
    return None


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True))
def transfer(from_account: str, to_account: str, amount: Annotated[int, Strict()]) -> str:
    """Move money between two accounts."""
    state = load()
    if amount <= 0:
        raise ValueError("amount must be a positive integer")
    for name in (from_account, to_account):
        if name == "closed" or not isinstance(state.get(name), int):
            raise ValueError(f"unknown account {name!r}")
    if from_account == to_account:
        raise ValueError("from_account and to_account must differ")
    if state[from_account] < amount:
        raise ValueError(f"{from_account} has insufficient funds")
    state[from_account] -= amount
    state[to_account] += amount
    save(state)
    return f"moved {amount} from {from_account} to {to_account}"


if __name__ == "__main__":
    server.run()
