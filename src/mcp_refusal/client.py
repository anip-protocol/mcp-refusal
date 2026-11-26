"""Client side of dev.anip/refusal: the extension, a parser, an opt-in recovery helper."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import anyio
from mcp.client import Client
from mcp.client.extension import ClientExtension
from mcp.types import CallToolResult

from mcp_refusal.model import (
    AUTOMATABLE,
    IDENTIFIER,
    REVISION,
    SETTINGS,
    MalformedRefusal,
    RecoveryClass,
    Refusal,
)

OnRefusal = Callable[[Refusal, CallToolResult, str], None]


class RefusalClientExtension(ClientExtension):
    identifier = IDENTIFIER

    def settings(self) -> dict[str, Any]:
        return dict(SETTINGS)


def server_supports(client: Client) -> bool:
    caps = client.server_capabilities
    extensions = getattr(caps, "extensions", None) if caps is not None else None
    if not isinstance(extensions, dict):
        return False
    settings = extensions.get(IDENTIFIER)
    return isinstance(settings, dict) and settings.get("revision") == REVISION


def parse_refusal(result: CallToolResult) -> Refusal | None:
    if not result.is_error or not result.meta or IDENTIFIER not in result.meta:
        return None
    try:
        return Refusal.from_wire(result.meta[IDENTIFIER])
    except MalformedRefusal:
        return None


@dataclass(frozen=True)
class RecoveryPolicy:
    automate: frozenset[str] = frozenset()
    max_retries: int = 2
    max_wait: float = 60.0


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


async def call_with_recovery(
    client: Client,
    name: str,
    arguments: dict[str, Any],
    policy: RecoveryPolicy = RecoveryPolicy(),
    on_refusal: OnRefusal | None = None,
    *,
    sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
    log: Callable[[str], None] | None = None,
) -> CallToolResult:
    def say(line: str) -> None:
        if log is not None:
            log(line)

    retries = 0
    while True:
        result = await client.call_tool(name, arguments)
        refusal = parse_refusal(result) if server_supports(client) else None
        if refusal is None:
            return result

        klass = refusal.recovery_class
        say(f"{name} refused: {refusal.type} ({refusal.action.value}, {klass.value})")

        def hand_over(reason: str) -> CallToolResult:
            say(f"handing over: {reason}")
            if on_refusal is not None:
                on_refusal(refusal, result, reason)
            return result

        if klass not in AUTOMATABLE:
            return hand_over(f"{klass.value} needs the application or a person")
        if name not in policy.automate:
            return hand_over(f"automatic recovery is not enabled for {name}")
        if retries >= policy.max_retries:
            return hand_over(f"retry limit of {policy.max_retries} reached")

        wait = 0.0
        if klass is RecoveryClass.WAIT_THEN_RETRY:
            if refusal.retry_after is not None:
                wait = refusal.retry_after
                if wait > policy.max_wait:
                    return hand_over(
                        f"retryAfter {_num(wait)} exceeds maxWait {_num(policy.max_wait)}"
                    )
            else:
                wait = min(2 * 2**retries, policy.max_wait)
            say(f"waiting {_num(wait)}s, then retrying ({retries + 1}/{policy.max_retries})")
            await sleep(wait)
        else:
            say(f"retrying now ({retries + 1}/{policy.max_retries})")
        retries += 1
