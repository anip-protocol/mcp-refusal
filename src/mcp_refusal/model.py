"""The dev.anip/refusal object: vocabulary, validation and wire form."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

IDENTIFIER = "dev.anip/refusal"
REVISION = "0.1"
SETTINGS = {"revision": REVISION}

_TYPE_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_MAX_STRING = 200
_MAX_SCOPES = 32
_WIRE_FIELDS = frozenset(
    {"type", "action", "recoveryClass", "retryAfter", "requiredScopes", "grantableBy"}
)


class Action(StrEnum):
    RETRY_NOW = "retry_now"
    WAIT_AND_RETRY = "wait_and_retry"
    REVALIDATE_STATE = "revalidate_state"
    PROVIDE_CREDENTIALS = "provide_credentials"
    REQUEST_BROADER_SCOPE = "request_broader_scope"
    REQUEST_APPROVAL = "request_approval"
    CONTACT_SERVICE_OWNER = "contact_service_owner"


class RecoveryClass(StrEnum):
    RETRY_NOW = "retry_now"
    WAIT_THEN_RETRY = "wait_then_retry"
    REVALIDATE_THEN_RETRY = "revalidate_then_retry"
    AUTHORIZE_THEN_RETRY = "authorize_then_retry"
    APPROVE_THEN_RETRY = "approve_then_retry"
    TERMINAL = "terminal"


MAPPING: dict[Action, RecoveryClass] = {
    Action.RETRY_NOW: RecoveryClass.RETRY_NOW,
    Action.WAIT_AND_RETRY: RecoveryClass.WAIT_THEN_RETRY,
    Action.REVALIDATE_STATE: RecoveryClass.REVALIDATE_THEN_RETRY,
    Action.PROVIDE_CREDENTIALS: RecoveryClass.AUTHORIZE_THEN_RETRY,
    Action.REQUEST_BROADER_SCOPE: RecoveryClass.AUTHORIZE_THEN_RETRY,
    Action.REQUEST_APPROVAL: RecoveryClass.APPROVE_THEN_RETRY,
    Action.CONTACT_SERVICE_OWNER: RecoveryClass.TERMINAL,
}

AUTOMATABLE = frozenset({RecoveryClass.RETRY_NOW, RecoveryClass.WAIT_THEN_RETRY})


class MalformedRefusal(ValueError):
    """The refusal object breaks the extension's rules."""


def _bounded_string(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise MalformedRefusal(f"{name} must be a string")
    if not value:
        raise MalformedRefusal(f"{name} must not be empty")
    if len(value) > _MAX_STRING:
        raise MalformedRefusal(f"{name} is longer than {_MAX_STRING} characters")
    if _CONTROL_RE.search(value):
        raise MalformedRefusal(f"{name} contains a control character")
    return value


def _format_number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


@dataclass(frozen=True)
class Refusal:
    type: str
    action: Action
    retry_after: float | None = None
    required_scopes: tuple[str, ...] | None = None
    grantable_by: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.type, str) or not _TYPE_RE.fullmatch(self.type):
            raise MalformedRefusal("type must match ^[a-z][a-z0-9_]{0,63}$")
        try:
            object.__setattr__(self, "action", Action(self.action))
        except ValueError:
            raise MalformedRefusal(f"unknown action {self.action!r}") from None

        if self.retry_after is not None:
            if self.action is not Action.WAIT_AND_RETRY:
                raise MalformedRefusal("retryAfter is only allowed with wait_and_retry")
            value = self.retry_after
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise MalformedRefusal("retryAfter must be a number")
            if not math.isfinite(value) or value < 0:
                raise MalformedRefusal("retryAfter must be finite and >= 0")

        if self.required_scopes is not None:
            if self.action is not Action.REQUEST_BROADER_SCOPE:
                raise MalformedRefusal("requiredScopes is only allowed with request_broader_scope")
            if isinstance(self.required_scopes, (str, bytes)) or not isinstance(
                self.required_scopes, (list, tuple)
            ):
                raise MalformedRefusal("requiredScopes must be an array")
            if not 1 <= len(self.required_scopes) <= _MAX_SCOPES:
                raise MalformedRefusal(f"requiredScopes must hold 1 to {_MAX_SCOPES} items")
            scopes = tuple(_bounded_string(s, "a required scope") for s in self.required_scopes)
            object.__setattr__(self, "required_scopes", scopes)

        if self.grantable_by is not None:
            _bounded_string(self.grantable_by, "grantableBy")

    @property
    def recovery_class(self) -> RecoveryClass:
        return MAPPING[self.action]

    def to_wire(self) -> dict[str, Any]:
        wire: dict[str, Any] = {
            "type": self.type,
            "action": self.action.value,
            "recoveryClass": self.recovery_class.value,
        }
        if self.retry_after is not None:
            wire["retryAfter"] = self.retry_after
        if self.required_scopes is not None:
            wire["requiredScopes"] = list(self.required_scopes)
        if self.grantable_by is not None:
            wire["grantableBy"] = self.grantable_by
        return wire

    @classmethod
    def from_wire(cls, data: Any) -> Refusal:
        if not isinstance(data, dict):
            raise MalformedRefusal("the refusal must be an object")
        unknown = set(data) - _WIRE_FIELDS
        if unknown:
            raise MalformedRefusal(f"unknown field(s): {', '.join(sorted(map(str, unknown)))}")
        for name in ("type", "action", "recoveryClass"):
            if name not in data:
                raise MalformedRefusal(f"missing required field {name}")
        action_value = data["action"]
        if not isinstance(action_value, str):
            raise MalformedRefusal("action must be a string")
        try:
            action = Action(action_value)
        except ValueError:
            raise MalformedRefusal(f"unknown action {action_value!r}") from None
        if data["recoveryClass"] != MAPPING[action].value:
            raise MalformedRefusal("recoveryClass does not match action")
        for name in ("retryAfter", "requiredScopes", "grantableBy"):
            if name in data and data[name] is None:
                raise MalformedRefusal(f"{name} must not be null")
        scopes = data.get("requiredScopes")
        if scopes is not None:
            if not isinstance(scopes, list):
                raise MalformedRefusal("requiredScopes must be an array")
            scopes = tuple(scopes)
        return cls(
            type=data["type"],
            action=action,
            retry_after=data.get("retryAfter"),
            required_scopes=scopes,
            grantable_by=data.get("grantableBy"),
        )

    def text(self) -> str:
        head = f"Refused: {self.type}. "
        match self.action:
            case Action.RETRY_NOW:
                tail = "Retry now."
            case Action.WAIT_AND_RETRY:
                if self.retry_after is None:
                    tail = "Wait before retrying."
                else:
                    tail = f"Retry after {_format_number(self.retry_after)} seconds."
            case Action.REVALIDATE_STATE:
                tail = "Re-read the current state before trying again."
            case Action.PROVIDE_CREDENTIALS:
                tail = "Credentials are needed; a person must provide them."
            case Action.REQUEST_BROADER_SCOPE:
                scopes = f" ({', '.join(self.required_scopes)})" if self.required_scopes else ""
                tail = f"A broader scope is needed{scopes}; the user must consent."
            case Action.REQUEST_APPROVAL:
                who = f" (from {self.grantable_by})" if self.grantable_by else ""
                tail = f"Approval is needed{who}."
            case Action.CONTACT_SERVICE_OWNER:
                tail = "Contact the service owner; this cannot be resolved automatically."
        return head + tail
