import pytest
from mcp.client import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from mcp_refusal import IDENTIFIER, Action, Refusal
from mcp_refusal.client import (
    RecoveryPolicy,
    RefusalClientExtension,
    call_with_recovery,
    parse_refusal,
    server_supports,
)
from mcp_refusal.server import RefusalExtension, refusal_result

SERVER_INFO = {"io.modelcontextprotocol/serverInfo": {"name": "x"}}


def refused(refusal: Refusal) -> CallToolResult:
    return refusal_result(refusal)


def ok() -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text="ok")])


class Caps:
    def __init__(self, extensions):
        self.extensions = extensions


class Fake:
    def __init__(self, results, extensions=None):
        self.results = list(results)
        self.calls: list = []
        if extensions is None:
            extensions = {IDENTIFIER: {"revision": "0.1"}}
        self.server_capabilities = Caps(extensions)

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return self.results.pop(0)


class Recorder:
    def __init__(self):
        self.sleeps: list = []
        self.handed: list = []

    async def sleep(self, seconds):
        self.sleeps.append(seconds)

    def on_refusal(self, refusal, result, reason):
        self.handed.append((refusal, result, reason))


async def run(fake, policy=RecoveryPolicy(), rec=None):
    rec = rec or Recorder()
    result = await call_with_recovery(
        fake, "transfer", {"amount": 1}, policy, rec.on_refusal, sleep=rec.sleep
    )
    return result, rec


WAIT1 = Refusal(type="rate_limited", action=Action.WAIT_AND_RETRY, retry_after=1)
WAIT2 = Refusal(type="rate_limited", action=Action.WAIT_AND_RETRY, retry_after=2)
WAIT = Refusal(type="rate_limited", action=Action.WAIT_AND_RETRY)
AUTO = RecoveryPolicy(automate=frozenset({"transfer"}))


def test_parse_refusal_reads_only_our_key():
    r = refused(WAIT1)
    r.meta = {**SERVER_INFO, **r.meta}
    assert parse_refusal(r) == WAIT1
    r.meta = dict(SERVER_INFO)
    assert parse_refusal(r) is None


def test_parse_refusal_needs_is_error():
    r = refused(WAIT1)
    r.is_error = False
    assert parse_refusal(r) is None


def test_parse_refusal_malformed_is_none():
    r = refused(WAIT1)
    r.meta = {IDENTIFIER: {"type": "BAD", "action": "nope"}}
    assert parse_refusal(r) is None
    r.meta = {IDENTIFIER: "x"}
    assert parse_refusal(r) is None


def test_server_supports():
    assert server_supports(Fake([]))
    assert not server_supports(Fake([], {IDENTIFIER: {"revision": "9"}}))
    assert not server_supports(Fake([], {}))
    none = Fake([])
    none.server_capabilities.extensions = None
    assert not server_supports(none)


async def test_off_by_default_hands_over_without_sleeping():
    fake = Fake([refused(WAIT1)])
    result, rec = await run(fake)
    assert result.is_error
    assert rec.sleeps == [] and len(fake.calls) == 1
    assert rec.handed[0][2] == "automatic recovery is not enabled for transfer"
    assert rec.handed[0][0] == WAIT1


async def test_plain_results_do_not_call_on_refusal():
    fake = Fake([ok()])
    _, rec = await run(fake)
    assert rec.handed == []
    plain = CallToolResult(content=[], is_error=True)
    _, rec = await run(Fake([plain]))
    assert rec.handed == []


async def test_waits_then_succeeds():
    fake = Fake([refused(WAIT2), ok()])
    result, rec = await run(fake, AUTO)
    assert not result.is_error
    assert rec.sleeps == [2] and len(fake.calls) == 2 and rec.handed == []


async def test_backoff_without_retry_after():
    fake = Fake([refused(WAIT)] * 3)
    result, rec = await run(fake, AUTO)
    assert result.is_error
    assert rec.sleeps == [2, 4] and len(fake.calls) == 3
    assert rec.handed[0][2] == "retry limit of 2 reached"


async def test_backoff_capped_by_max_wait():
    fake = Fake([refused(WAIT)] * 4)
    _, rec = await run(fake, RecoveryPolicy(automate=frozenset({"transfer"}), max_retries=3, max_wait=3.0))
    assert rec.sleeps == [2, 3.0, 3.0]


async def test_long_retry_after_handed_over():
    long = Refusal(type="rate_limited", action=Action.WAIT_AND_RETRY, retry_after=3600)
    fake = Fake([refused(long)])
    _, rec = await run(fake, AUTO)
    assert rec.handed[0][2] == "retryAfter 3600 exceeds maxWait 60"
    assert rec.sleeps == [] and len(fake.calls) == 1


async def test_retry_now_is_immediate():
    now = Refusal(type="busy", action=Action.RETRY_NOW)
    fake = Fake([refused(now), ok()])
    result, rec = await run(fake, AUTO)
    assert not result.is_error
    assert rec.sleeps == [] and len(fake.calls) == 2


@pytest.mark.parametrize(
    "action",
    [
        Action.REVALIDATE_STATE,
        Action.PROVIDE_CREDENTIALS,
        Action.REQUEST_BROADER_SCOPE,
        Action.REQUEST_APPROVAL,
        Action.CONTACT_SERVICE_OWNER,
    ],
)
async def test_never_automated(action):
    kwargs = {"required_scopes": ("a",)} if action is Action.REQUEST_BROADER_SCOPE else {}
    r = Refusal(type="denied", action=action, **kwargs)
    fake = Fake([refused(r)])
    _, rec = await run(fake, AUTO)
    assert len(fake.calls) == 1 and rec.sleeps == []
    assert rec.handed[0][2] == f"{r.recovery_class.value} needs the application or a person"


async def test_class_reason_wins_over_not_enabled():
    r = Refusal(type="denied", action=Action.CONTACT_SERVICE_OWNER)
    _, rec = await run(Fake([refused(r)]))
    assert rec.handed[0][2] == "terminal needs the application or a person"


async def test_same_arguments_on_retry():
    fake = Fake([refused(WAIT1), ok()])
    await run(fake, AUTO)
    assert fake.calls == [("transfer", {"amount": 1})] * 2


async def test_ignores_objects_from_server_with_other_revision():
    fake = Fake([refused(WAIT1)], {IDENTIFIER: {"revision": "9"}})
    result, rec = await run(fake, AUTO)
    assert result.is_error and rec.handed == [] and len(fake.calls) == 1


async def test_log_receives_lines():
    lines: list = []
    fake = Fake([refused(WAIT1), ok()])
    rec = Recorder()
    await call_with_recovery(
        fake, "transfer", {}, AUTO, rec.on_refusal, sleep=rec.sleep, log=lines.append
    )
    assert lines and all(isinstance(x, str) for x in lines)


async def test_end_to_end_in_process():
    ext = RefusalExtension()
    server = MCPServer("t", extensions=[ext])
    seen: list = []

    @server.tool()
    def transfer(amount: int) -> str:
        return "ok"

    @ext.guard("transfer")
    def guard(args, ctx):
        seen.append(args)
        if len(seen) == 1:
            return Refusal(type="rate_limited", action=Action.WAIT_AND_RETRY, retry_after=0)
        return None

    rec = Recorder()
    async with Client(server, extensions=[RefusalClientExtension()]) as c:
        assert server_supports(c)
        result = await call_with_recovery(
            c, "transfer", {"amount": 1}, AUTO, rec.on_refusal, sleep=rec.sleep
        )
    assert not result.is_error
    assert len(seen) == 2 and rec.sleeps == [0] and rec.handed == []


def test_parse_refusal_huge_retry_after_is_none():
    r = refused(WAIT1)
    r.meta = {IDENTIFIER: {**WAIT1.to_wire(), "retryAfter": 10**400}}
    assert parse_refusal(r) is None


def test_parse_refusal_never_raises():
    class Hostile(dict):
        def __iter__(self):
            raise RuntimeError("hostile")

        def keys(self):
            raise RuntimeError("hostile")

    r = refused(WAIT1)
    r.meta = {IDENTIFIER: Hostile(WAIT1.to_wire())}
    assert parse_refusal(r) is None


async def test_huge_retry_after_does_not_crash_recovery():
    r = refused(WAIT1)
    r.meta = {IDENTIFIER: {**WAIT1.to_wire(), "retryAfter": 10**400}}
    result, rec = await run(Fake([r]), AUTO)
    assert result is r and rec.handed == [] and rec.sleeps == []


async def test_max_retries_zero_hands_over_at_once():
    fake = Fake([refused(WAIT1)])
    _, rec = await run(fake, RecoveryPolicy(automate=frozenset({"transfer"}), max_retries=0))
    assert len(fake.calls) == 1 and rec.sleeps == []
    assert rec.handed[0][2] == "retry limit of 0 reached"


def test_policy_converts_a_set_to_frozenset():
    policy = RecoveryPolicy(automate={"transfer"}, max_wait=5)
    assert policy.automate == frozenset({"transfer"})
    assert isinstance(policy.automate, frozenset)
    assert policy.max_wait == 5.0 and isinstance(policy.max_wait, float)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"automate": "transfer"},
        {"automate": ["transfer"]},
        {"automate": frozenset({1})},
        {"max_retries": -1},
        {"max_retries": True},
        {"max_retries": 1.5},
        {"max_retries": "2"},
        {"max_wait": float("nan")},
        {"max_wait": float("inf")},
        {"max_wait": -1.0},
        {"max_wait": True},
        {"max_wait": "60"},
        {"max_wait": 10**400},
    ],
    ids=lambda kw: f"{next(iter(kw))}={next(iter(kw.values()))!r}"[:40],
)
def test_policy_rejects_invalid_values(kwargs):
    with pytest.raises((TypeError, ValueError)):
        RecoveryPolicy(**kwargs)
