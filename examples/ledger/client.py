"""Run the five ledger scenarios against server.py and print a transcript."""

import asyncio
import json
import sys
import tempfile
from pathlib import Path

from mcp import StdioServerParameters
from mcp.client import Client

from mcp_refusal import (
    RecoveryPolicy,
    RefusalClientExtension,
    call_with_recovery,
    parse_refusal,
)

SERVER = Path(__file__).with_name("server.py")
POLICY = RecoveryPolicy(automate=frozenset({"transfer"}))
INITIAL = {"alice": 5000, "bob": 0, "dave": 100, "closed": ["dave"]}
OK = "ok"
HANDED = "handed over"

# heading, extra server flags, call, expected ending, expected reason, expected alice balance
SCENARIOS = [
    ("Scenario 1: rate limited, the client waits and retries", [],
     ("alice", "bob", 100), OK, None, 4900),
    ("Scenario 2: approval needed, handed over", [],
     ("alice", "bob", 2000), HANDED, "approve_then_retry needs the application or a person", 5000),
    ("Scenario 3: account closed, terminal, handed over", [],
     ("dave", "bob", 10), HANDED, "terminal needs the application or a person", 5000),
    ("Scenario 4: server asks for an hour, client refuses to wait", ["--misbehave", "long-wait"],
     ("alice", "bob", 100), HANDED, "retryAfter 3600 exceeds maxWait 60", 5000),
    ("Scenario 5: server never stops rate limiting, retry limit", ["--misbehave", "always-wait"],
     ("alice", "bob", 100), HANDED, "retry limit of 2 reached", 5000),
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
        refusal = parse_refusal(result)
        if refusal is not None:
            say("  refusal: " + json.dumps(refusal.to_wire()))
        return result


async def run_scenario(heading, flags, call, outcome, reason, alice) -> bool:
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
                lambda refusal, res, why: handed.append(why),
                log=lambda line: say(f"  {line}"),
            )
        if handed:
            say(f"decision: handed over to the application or a person; reason: {handed[0]}")
        else:
            say(f"decision: call went through: {result.content[0].text}")
        balances = json.loads(state.read_text())
        say(f"final balances: {json.dumps(balances)}")
    ended = HANDED if handed else OK
    good = ended == outcome and (reason is None or handed[:1] == [reason])
    good = good and balances["alice"] == alice
    say(f"expected ending: {outcome}: {'yes' if good else 'NO'}")
    return good


async def main() -> int:
    results = [await run_scenario(*s) for s in SCENARIOS]
    say()
    say(f"{sum(results)}/{len(results)} scenarios ended as expected")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
