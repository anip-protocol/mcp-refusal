# mcp-refusal

`dev.anip/refusal` is an MCP extension for tool calls that a server refuses. Today a refused call returns `isError: true` and free text, which a model can read but a client cannot act on. The extension adds one structured object to that error result: what kind of refusal it is, what would resolve it, how a client may recover, and who can grant what is missing. This repository holds the specification and a Python reference implementation on the official MCP Python SDK (`mcp` 2.3.x).

Status: Draft, revision 0.1; not yet proposed to any MCP group.

## Install

```sh
uv pip install -e .
```

Python 3.12 or later.

## Server

A guard runs before the tool body. When it returns a `Refusal`, the tool never runs, and the client gets an error result whose text states what the object says.

```python
from mcp.server.mcpserver import MCPServer
from mcp_refusal import Action, Refusal, RefusalExtension

refusals = RefusalExtension()
server = MCPServer("ledger", extensions=[refusals])

@server.tool()
def transfer(from_account: str, to_account: str, amount: int) -> str:
    return "done"

@refusals.guard("transfer")
def needs_approval(arguments, ctx):
    if arguments["amount"] > 1000:
        return Refusal(type="approval_required", action=Action.REQUEST_APPROVAL,
                       grantable_by="role:treasury-approver")
    return None
```

## Client

Automatic recovery is off unless the application names the tool. It covers only `retry_now` and `wait_then_retry`, within the caps (2 retries, 60 seconds per wait). Every other refusal goes to `on_refusal` with the reason.

```python
from mcp.client import Client
from mcp_refusal import RecoveryPolicy, RefusalClientExtension, call_with_recovery

def on_refusal(refusal, result, reason):
    print(f"refused ({refusal.type}): {reason}")

async with Client(server, extensions=[RefusalClientExtension()]) as client:
    policy = RecoveryPolicy(automate=frozenset({"transfer"}))
    args = {"from_account": "alice", "to_account": "bob", "amount": 2000}
    result = await call_with_recovery(client, "transfer", args, policy, on_refusal)
```

## More

- The specification: [`spec/refusal.md`](spec/refusal.md).
- A runnable demo with three refusals and the client's caps: [`examples/ledger/`](examples/ledger/).

## Licence

Apache-2.0.
