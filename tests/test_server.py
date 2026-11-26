import pytest
from mcp.client import Client
from mcp.client.extension import advertise
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult

from mcp_refusal import IDENTIFIER, SETTINGS, Action, Refusal
from mcp_refusal.server import RefusalExtension, Refused, refusal_result

REFUSAL = Refusal(type="rate_limited", action=Action.WAIT_AND_RETRY, retry_after=2)


def build(guard=None):
    ext = RefusalExtension()
    server = MCPServer("t", extensions=[ext])
    ran: list = []

    @server.tool()
    def transfer(amount: int) -> str:
        ran.append(amount)
        return "ok"

    if guard:
        ext.guard("transfer")(guard)
    return ext, server, ran


def adv(settings=SETTINGS):
    return Client_args(settings)


def Client_args(settings):
    return [advertise(IDENTIFIER, settings)]


def refuse_positive(args, ctx):
    return REFUSAL if args["amount"] > 0 else None


async def refuse_positive_async(args, ctx):
    return refuse_positive(args, ctx)


async def test_guard_refuses_before_the_body():
    _, server, ran = build(refuse_positive)
    async with Client(server, extensions=adv()) as c:
        r = await c.call_tool("transfer", {"amount": 1})
    assert r.is_error is True
    assert r.meta[IDENTIFIER] == REFUSAL.to_wire()
    assert ran == []
    assert r.content[0].text.endswith(REFUSAL.text())


async def test_guard_returning_none_runs_the_body():
    _, server, ran = build(refuse_positive)
    async with Client(server, extensions=adv()) as c:
        r = await c.call_tool("transfer", {"amount": -5})
    assert not r.is_error
    assert ran == [-5]


async def test_async_guard():
    _, server, ran = build(refuse_positive_async)
    async with Client(server, extensions=adv()) as c:
        r = await c.call_tool("transfer", {"amount": 1})
        ok = await c.call_tool("transfer", {"amount": 0})
    assert r.is_error and r.meta[IDENTIFIER] == REFUSAL.to_wire()
    assert not ok.is_error
    assert ran == [0]


async def test_guard_that_raises_fails_closed():
    def boom(args, ctx):
        raise RuntimeError("x")

    _, server, ran = build(boom)
    async with Client(server, extensions=adv()) as c:
        r = await c.call_tool("transfer", {"amount": 1})
    assert r.is_error
    assert IDENTIFIER not in (r.meta or {})
    assert ran == []
    assert not r.content[0].text.startswith("Refused:")


async def test_object_omitted_for_other_revision():
    _, server, _ = build(refuse_positive)
    async with Client(server, extensions=adv({"revision": "9"})) as c:
        r = await c.call_tool("transfer", {"amount": 1})
    assert r.is_error
    assert IDENTIFIER not in (r.meta or {})


async def test_object_omitted_for_client_that_did_not_advertise():
    _, server, ran = build(refuse_positive)
    async with Client(server, extensions=adv()) as c:
        a = await c.call_tool("transfer", {"amount": 1})
    async with Client(server) as c:
        p = await c.call_tool("transfer", {"amount": 1})
    assert p.is_error
    assert p.content[0].text == a.content[0].text
    assert IDENTIFIER not in (p.meta or {})
    assert ran == []


async def test_refusable_sync_and_async_tools():
    ext = RefusalExtension()
    server = MCPServer("t", extensions=[ext])
    refusal = Refusal(type="policy_denied", action=Action.CONTACT_SERVICE_OWNER)

    @server.tool()
    @ext.refusable
    def close(account: str) -> str:
        raise Refused(refusal, message="Account closed.")

    @server.tool()
    @ext.refusable
    async def aclose(account: str) -> str:
        raise Refused(refusal, message="Account closed.")

    tools = {t.name: t for t in (await _list(server, adv())).tools}
    assert "account" in tools["close"].input_schema["properties"]
    assert "account" in tools["aclose"].input_schema["properties"]
    async with Client(server, extensions=adv()) as c:
        for name in ("close", "aclose"):
            r = await c.call_tool(name, {"account": "a"})
            assert r.is_error
            assert r.meta[IDENTIFIER] == refusal.to_wire()
            assert r.content[0].text == "Account closed. " + refusal.text()
    async with Client(server) as c:
        r = await c.call_tool("close", {"account": "a"})
        assert r.is_error and IDENTIFIER not in (r.meta or {})


async def _list(server, exts):
    async with Client(server, extensions=exts) as c:
        return await c.list_tools()


async def test_passthrough_result_stripped_for_plain_client():
    ext = RefusalExtension()
    server = MCPServer("t", extensions=[ext])

    @server.tool()
    def direct() -> CallToolResult:
        return refusal_result(REFUSAL)

    async with Client(server) as c:
        r = await c.call_tool("direct", {})
    assert r.is_error
    assert IDENTIFIER not in (r.meta or {})
    async with Client(server, extensions=adv()) as c:
        r = await c.call_tool("direct", {})
    assert r.meta[IDENTIFIER] == REFUSAL.to_wire()


async def test_server_advertises_settings():
    _, server, _ = build()
    async with Client(server, extensions=adv()) as c:
        assert c.server_capabilities.extensions[IDENTIFIER] == {"revision": "0.1"}


def test_guard_registered_twice_raises():
    ext = RefusalExtension()
    ext.guard("a")(lambda a, c: None)
    with pytest.raises(ValueError):
        ext.guard("a")(lambda a, c: None)
