"""Client side of dev.anip/refusal: the extension, a parser, an opt-in recovery helper."""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable, Set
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
    RecoveryClass,
    Refusal,
    format_number,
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
    """Return the refusal object on an error result, or None.

    Returns None when the result is not an error, carries no object, or the object is
    malformed. The object comes from the server and is untrusted, so this never raises.

    It does not check negotiation. An application should check ``server_supports(client)``
    first and ignore objects from a server that did not advertise the same revision, as
    ``call_with_recovery`` does.
    """
    try:
        if not result.is_error or not result.meta or IDENTIFIER not in result.meta:
            return None
        return Refusal.from_wire(result.meta[IDENTIFIER])
    except Exception:
        return None


@dataclass(frozen=True)
class RecoveryPolicy:
    """What ``call_with_recovery`` may do on its own.

    ``automate`` names the tools whose ``retry_now`` and ``wait_then_retry`` refusals may be
    retried automatically (a set of tool names, never a single string). ``max_retries`` caps
    automatic retries per call; ``max_wait`` caps any single wait, in seconds.
    """

    automate: frozenset[str] = frozenset()
    max_retries: int = 2
    max_wait: float = 60.0

    def __post_init__(self) -> None:
        automate = self.automate
        if isinstance(automate, (str, bytes)) or not isinstance(automate, Set):
            raise TypeError("automate must be a set of tool names, not a string")
        if not all(isinstance(name, str) for name in automate):
            raise TypeError("automate must hold only tool names (strings)")
        object.__setattr__(self, "automate", frozenset(automate))

        retries = self.max_retries
        if isinstance(retries, bool) or not isinstance(retries, int):
            raise TypeError("max_retries must be an integer")
        if retries < 0:
            raise ValueError("max_retries must be >= 0")

        wait = self.max_wait
        if isinstance(wait, bool) or not isinstance(wait, (int, float)):
            raise TypeError("max_wait must be a number")
        try:
            wait = float(wait)
        except OverflowError:
            wait = math.inf
        if not math.isfinite(wait) or wait < 0:
            raise ValueError("max_wait must be finite and >= 0")
        object.__setattr__(self, "max_wait", wait)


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
                    limit = format_number(policy.max_wait)
                    return hand_over(f"retryAfter {format_number(wait)} exceeds maxWait {limit}")
            else:
                wait = min(2 * 2**retries, policy.max_wait)
            attempt = f"{retries + 1}/{policy.max_retries}"
            say(f"waiting {format_number(wait)}s, then retrying ({attempt})")
            await sleep(wait)
        else:
            say(f"retrying now ({retries + 1}/{policy.max_retries})")
        retries += 1
