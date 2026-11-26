"""Server side of dev.anip/refusal: pre-execution guards and refusal results."""

from __future__ import annotations

import functools
import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from mcp.server.extension import Extension
from mcp.server.context import ServerRequestContext
from mcp.types import CallToolResult, TextContent

from mcp_refusal.model import IDENTIFIER, REVISION, SETTINGS, Refusal

logger = logging.getLogger(__name__)

GUARD_ERROR_TEXT = "The server could not evaluate this call."


class Refused(Exception):
    """A refusal, with an optional message from the server.

    Raise it inside a tool decorated with ``RefusalExtension.refusable``, or return it from
    a guard, to refuse the call. ``message`` is the server's own explanation; it comes
    before the refusal's sentence in the text content and must not contradict the object
    or suggest a recovery the object does not allow.

    Raising it asserts that the tool made no change before the raise. Raise it only before
    the tool changes anything; a failure after a change is a plain error.
    """

    def __init__(self, refusal: Refusal, message: str | None = None):
        super().__init__(message or refusal.text())
        self.refusal = refusal
        self.message = message


GuardOutcome = Refusal | Refused | None
Guard = Callable[
    [dict[str, Any], ServerRequestContext],
    GuardOutcome | Awaitable[GuardOutcome],
]


def refusal_result(refusal: Refusal, message: str | None = None) -> CallToolResult:
    """Build the error result that carries ``refusal``.

    The text content is ``refusal.text()``, preceded by ``message`` when one is given, so
    the text always states what the object says. A tool may return this result directly.
    The extension removes the object for a client that did not advertise the extension.
    Returning it asserts that the tool made no change.
    """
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


def _guard_error() -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=GUARD_ERROR_TEXT)], is_error=True)


class RefusalExtension(Extension):
    """Server side of ``dev.anip/refusal``.

    Pass an instance to ``MCPServer(..., extensions=[...])``. The server then advertises the
    extension, runs registered guards before their tools, and attaches the refusal object
    only for clients that advertised the same revision. Two ways to refuse:

    - ``guard(tool)``: a function that runs before the tool body and may refuse the call.
    - ``refusable``: a decorator that lets the tool body ``raise Refused(...)``.
    """

    identifier = IDENTIFIER

    def __init__(self) -> None:
        self._guards: dict[str, Guard] = {}

    def settings(self) -> dict[str, Any]:
        return dict(SETTINGS)

    def guard(self, tool: str) -> Callable[[Guard], Guard]:
        """Register a guard that runs before the tool named ``tool``.

        The guard is called as ``guard(arguments, ctx)`` and may be sync or async.
        ``arguments`` is a copy of the arguments exactly as the client sent them, before
        the SDK validates or coerces them: ``{}`` for a call without arguments, and values
        of any JSON type. With the SDK's default (lax) validation a tool parameter typed
        ``int`` also accepts ``"5000"`` and one typed ``bool`` accepts ``"yes"``, ``"on"``
        or ``1``, so the guard may see a string where the body later gets a number.
        Declare strict parameter types (``Annotated[int, Strict()]``, ``StrictBool``) or
        treat any unexpected type as a reason to refuse or raise. ``ctx`` is the request's
        ``ServerRequestContext``.

        Return None to let the call run, a ``Refusal`` to refuse it, or a ``Refused`` to
        refuse it with the server's own message. If the guard raises, or returns anything
        else, the call fails closed: the tool does not run and the client gets a plain
        error without the object. The failure is logged to ``mcp_refusal.server``.

        A guard must not change state; it only decides. One guard per tool.
        """

        def register(fn: Guard) -> Guard:
            if tool in self._guards:
                raise ValueError(f"a guard is already registered for tool {tool!r}")
            self._guards[tool] = fn
            return fn

        return register

    def refusable(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        """Let a tool body refuse by raising ``Refused``.

        Raising ``Refused`` asserts that the tool made no change before the raise, so raise
        it only before any change. Put ``@server.tool()`` above ``@ext.refusable``. Without
        this decorator, or with the order swapped, the SDK turns ``Refused`` into a plain
        "Error executing tool <name>" result with no object.
        """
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
                outcome = guard(dict(params.arguments or {}), ctx)
                if inspect.isawaitable(outcome):
                    outcome = await outcome
            except Exception:
                logger.exception("guard for tool %r raised; the call fails closed", params.name)
                result = _guard_error()
            else:
                if isinstance(outcome, Refusal):
                    result = refusal_result(outcome)
                elif isinstance(outcome, Refused):
                    result = refusal_result(outcome.refusal, outcome.message)
                elif outcome is not None:
                    logger.error(
                        "guard for tool %r returned %s, not a Refusal, Refused or None;"
                        " the call fails closed",
                        params.name,
                        type(outcome).__name__,
                    )
                    result = _guard_error()
        if result is None:
            result = await call_next(ctx)
        return result if _advertised(ctx) else _strip(result)
