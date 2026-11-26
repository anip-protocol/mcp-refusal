"""Run the five ledger scenarios against server.py and print a transcript."""

import asyncio
import json
import sys
import tempfile
from pathlib import Path

from mcp import StdioServerParameters
from mcp.client import Client

from mcp_refusal import (
    Action,
    RecoveryPolicy,
    RefusalClientExtension,
    call_with_recovery,
    parse_refusal,
    server_supports,
)

SERVER = Path(__file__).with_name("server.py")
POLICY = RecoveryPolicy(automate=frozenset({"transfer"}))
INITIAL = {"alice": 5000, "bob": 0, "dave": 100, "closed": ["dave"]}
MOVED = {**INITIAL, "alice": 4900, "bob": 100}
OK = "ok"
HANDED = "handed over"

# heading, extra server flags, call, expected ending, expected reason, expected final state
# (a handed-over call must leave the whole state as it was)
SCENARIOS = [
    ("Scenario 1: rate limited, the client waits and retries", [],
     ("alice", "bob", 100), OK, None, MOVED),
    ("Scenario 2: approval needed, handed over", [],
     ("alice", "bob", 2000), HANDED, "approve_then_retry needs the application or a person",
     INITIAL),
    ("Scenario 3: account closed, terminal, handed over", [],
     ("dave", "bob", 10), HANDED, "terminal needs the application or a person", INITIAL),
    ("Scenario 4: server asks for an hour, client refuses to wait", ["--misbehave", "long-wait"],
     ("alice", "bob", 100), HANDED, "retryAfter 3600 exceeds maxWait 60", INITIAL),
    ("Scenario 5: server never stops rate limiting, retry limit", ["--misbehave", "always-wait"],
     ("alice", "bob", 100), HANDED, "retry limit of 2 reached", INITIAL),
]


def say(line: str = "") -> None:
    print(line, flush=True)


class Showing:
    """Wraps a client and prints every refusal object it receives."""

    def __init__(self, client: Client):
        self._client = client

    def __getattr__(self, name):
        return getattr(self._client, name)

    async def call_tool(self, name, arguments):
        result = await self._client.call_tool(name, arguments)
        refusal = parse_refusal(result) if server_supports(self._client) else None
        if refusal is not None:
            say("  refusal: " + json.dumps(refusal.to_wire()))
        return result


async def run_scenario(heading, flags, call, outcome, reason, expected_state) -> bool:
    say()
    say(f"== {heading}")
    src, dst, amount = call
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp) / "ledger.json"
        state.write_text(json.dumps(INITIAL))
        params = StdioServerParameters(
            command=sys.executable, args=[str(SERVER), "--state", str(state), *flags]
        )
        handed: list = []
        arguments = {"from_account": src, "to_account": dst, "amount": amount}
        say(f"call: transfer({json.dumps(arguments)})")
        async with Client(params, extensions=[RefusalClientExtension()]) as client:
            result = await call_with_recovery(
                Showing(client),
                "transfer",
                arguments,
                POLICY,
                lambda refusal, res, why: handed.append((refusal, why)),
                log=lambda line: say(f"  {line}"),
            )
        if handed:
            refusal, why = handed[0]
            say(f"decision: handed over to the application or a person; reason: {why}")
            if refusal.grantable_by is not None:
                need = "approval" if refusal.action is Action.REQUEST_APPROVAL else "a grant"
                say(f"  needs {need} from {refusal.grantable_by}")
        else:
            say(f"decision: call went through: {result.content[0].text}")
        balances = json.loads(state.read_text())
        say(f"final balances: {json.dumps(balances)}")
    ended = HANDED if handed else OK
    good = ended == outcome and (reason is None or [w for _, w in handed[:1]] == [reason])
    good = good and balances == expected_state
    say(f"expected ending: {outcome}: {'yes' if good else 'NO'}")
    return good


async def main() -> int:
    results = [await run_scenario(*s) for s in SCENARIOS]
    say()
    say(f"{sum(results)}/{len(results)} scenarios ended as expected")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
