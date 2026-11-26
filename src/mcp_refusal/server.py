"""Server side of dev.anip/refusal: pre-execution guards and refusal results."""

from __future__ import annotations

import functools
import inspect
from collections.abc import Awaitable, Callable
from typing import Any

from mcp.server.extension import Extension
from mcp.server.context import ServerRequestContext
from mcp.types import CallToolResult, TextContent

from mcp_refusal.model import IDENTIFIER, REVISION, SETTINGS, Refusal

Guard = Callable[
    [dict[str, Any], ServerRequestContext],
    Refusal | None | Awaitable[Refusal | None],
]

GUARD_ERROR_TEXT = "The server could not evaluate this call."


class Refused(Exception):
    """Raised inside a ``refusable`` tool to refuse the call."""

    def __init__(self, refusal: Refusal, message: str | None = None):
        super().__init__(message or refusal.text())
        self.refusal = refusal
        self.message = message


def refusal_result(refusal: Refusal, message: str | None = None) -> CallToolResult:
    text = f"{message} {refusal.text()}" if message else refusal.text()
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        is_error=True,
        _meta={IDENTIFIER: refusal.to_wire()},
    )


def _advertised(ctx: ServerRequestContext) -> bool:
    caps = ctx.session.client_capabilities
    entry = ((caps.extensions if caps else None) or {}).get(IDENTIFIER)
    return isinstance(entry, dict) and entry.get("revision") == REVISION


def _strip(result: Any) -> Any:
    if isinstance(result, CallToolResult) and result.meta and IDENTIFIER in result.meta:
        meta = {k: v for k, v in result.meta.items() if k != IDENTIFIER}
        return result.model_copy(update={"meta": meta or None})
    return result


class RefusalExtension(Extension):
    identifier = IDENTIFIER

    def __init__(self) -> None:
        self._guards: dict[str, Guard] = {}

    def settings(self) -> dict[str, Any]:
        return SETTINGS

    def guard(self, tool: str) -> Callable[[Guard], Guard]:
        def register(fn: Guard) -> Guard:
            if tool in self._guards:
                raise ValueError(f"a guard is already registered for tool {tool!r}")
            self._guards[tool] = fn
            return fn

        return register

    def refusable(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def awrapper(*args: Any, **kwargs: Any) -> Any:
                try:
                    return await fn(*args, **kwargs)
                except Refused as e:
                    return refusal_result(e.refusal, e.message)

            return awrapper

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return fn(*args, **kwargs)
            except Refused as e:
                return refusal_result(e.refusal, e.message)

        return wrapper

    async def intercept_tool_call(self, params: Any, ctx: Any, call_next: Any) -> Any:
        guard = self._guards.get(params.name)
        result: Any = None
        if guard is not None:
            try:
                outcome = guard(params.arguments or {}, ctx)
                if inspect.isawaitable(outcome):
                    outcome = await outcome
            except Exception:
                result = CallToolResult(
                    content=[TextContent(type="text", text=GUARD_ERROR_TEXT)],
                    is_error=True,
                )
            else:
                if outcome is not None:
                    result = refusal_result(outcome)
        if result is None:
            result = await call_next(ctx)
        return result if _advertised(ctx) else _strip(result)
