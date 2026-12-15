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

A guard may also return `Refused(refusal, message)` to put the server's own explanation before the object's sentence.

### What a guard sees

The guard runs before the SDK validates the arguments. It gets a copy of the arguments exactly as the client sent them, before validation or coercion, and `{}` for a call without arguments. With the SDK's default validation a parameter typed `int` also accepts `"5000"`, and one typed `bool` accepts `"yes"`, `"on"` or `1`; the body gets the coerced value, but the guard sees the raw one. Declare strict parameter types (`Annotated[int, Strict()]`, `StrictBool`), or treat any unexpected type as a reason to refuse or raise. Raising fails closed: the tool does not run and the client gets a plain error without the object. In the example above, `"5000"` makes the comparison raise a `TypeError`, so that call fails closed. A guard that returns anything other than a `Refusal`, a `Refused` or `None` fails closed the same way. Both failures are logged to `mcp_refusal.server`. A guard must not change state; it only decides.

### Refusing from inside the tool

When the decision needs the tool's own work, decorate the tool with `refusable` and raise `Refused`:

```python
from mcp_refusal import Refused

@server.tool()
@refusals.refusable
def close_account(account: str) -> str:
    if account == "treasury":
        raise Refused(Refusal(type="policy_denied", action=Action.CONTACT_SERVICE_OWNER),
                      "The treasury account cannot be closed.")
    return "closed"
```

Raising `Refused` asserts that the tool made no change before the raise, so raise it only before any change. A failure after a change is a plain error. Put `@server.tool()` above `@refusals.refusable`. Raising `Refused` without the decorator, or with the order swapped, gives a plain "Error executing tool" result with no object. A tool may also return `refusal_result(refusal, message)` directly.

## Client

Automatic recovery is off unless the application names the tool. It covers only `retry_now` and `wait_then_retry`, within the caps (2 retries, 60 seconds per wait). Every other refusal goes to `on_refusal` with the reason: the client hands the object to the application.

```python
import anyio
from mcp.client import Client
from mcp_refusal import RecoveryPolicy, RefusalClientExtension, call_with_recovery

def on_refusal(refusal, result, reason):
    print(f"refused ({refusal.type}): {reason}")

async def main():
    async with Client(server, extensions=[RefusalClientExtension()]) as client:
        policy = RecoveryPolicy(automate=frozenset({"transfer"}))
        args = {"from_account": "alice", "to_account": "bob", "amount": 2000}
        result = await call_with_recovery(client, "transfer", args, policy, on_refusal)

anyio.run(main)
```

To read the object yourself, call `parse_refusal(result)`. It does not check negotiation: check `server_supports(client)` first, as `call_with_recovery` does, and ignore objects from a server that did not advertise the same revision.

## More

- The specification: [`spec/refusal.md`](spec/refusal.md).
- A runnable demo with three refusals and the client's caps: [`examples/ledger/`](examples/ledger/).

## Licence

Apache-2.0.
