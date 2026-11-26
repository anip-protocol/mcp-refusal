"""A tiny ledger MCP server that refuses transfers with dev.anip/refusal."""

import argparse
import json
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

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
    if arguments.get("amount", 0) > 1000:
        return Refusal(
            type="approval_required",
            action=Action.REQUEST_APPROVAL,
            grantable_by="role:treasury-approver",
        )
    if first:
        return Refusal(type="rate_limited", action=Action.WAIT_AND_RETRY, retry_after=2)
    return None


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True))
def transfer(from_account: str, to_account: str, amount: int) -> str:
    """Move money between two accounts."""
    state = load()
    if state.get(from_account, 0) < amount:
        raise ValueError(f"{from_account} has insufficient funds")
    state[from_account] -= amount
    state[to_account] = state.get(to_account, 0) + amount
    STATE.write_text(json.dumps(state))
    return f"moved {amount} from {from_account} to {to_account}"


if __name__ == "__main__":
    server.run()
