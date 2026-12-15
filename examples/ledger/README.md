# Ledger demo

A one-tool MCP server (`transfer`) that refuses calls with `dev.anip/refusal`, and a client that
recovers from the refusals it is allowed to and hands the rest over.

## Run it

    .venv/bin/python examples/ledger/client.py

It runs five scenarios (about six seconds), prints a transcript, and exits 0 when each one ends as
expected: the right ending and reason, and the whole final state as expected (a handed-over call
leaves every balance as it was). Every scenario gets a fresh state file in a temporary directory and its own server process.

| # | Server behaviour | What the client does |
|---|------------------|----------------------|
| 1 | First call is rate limited (`retryAfter` 2) | Waits 2 s, retries, succeeds; alice ends at 4900, bob at 100 |
| 2 | Amount over 1000 needs approval | Hands over (`approve_then_retry`) and prints who must approve; balances unchanged |
| 3 | Source account is closed | Hands over (`terminal`); balances unchanged |
| 4 | `--misbehave long-wait`: `retryAfter` 3600 | Hands over without waiting (exceeds `maxWait` 60) |
| 5 | `--misbehave always-wait`: `retryAfter` 1 forever | Two retries, then hands over (retry limit of 2) |

## The server on its own

    python examples/ledger/server.py --state PATH [--misbehave {long-wait,always-wait}]

The state file is a flat JSON object of account name to integer balance plus `"closed": [names]`,
for example `{"alice": 5000, "bob": 0, "dave": 100, "closed": ["dave"]}`. The server reads it on
every call and writes it only after a successful transfer. The "first call is rate limited" flag
lives in process memory, never in the file.

## Later: the harness

The harness plan drives this same server command line from an MCP client under test. That step is
not part of this demo.
