import json
import re
from pathlib import Path

import pytest

from mcp_refusal import MalformedRefusal, Refusal

SPEC = Path(__file__).resolve().parent.parent / "spec" / "refusal.md"


def blocks(tag: str) -> list[str]:
    text = SPEC.read_text(encoding="utf-8")
    return re.findall(rf"^```json {tag}\n(.*?)^```$", text, flags=re.MULTILINE | re.DOTALL)


def test_every_spec_example_is_valid():
    found = blocks("refusal")
    assert len(found) >= 4
    for block in found:
        Refusal.from_wire(json.loads(block))


def test_every_malformed_example_is_rejected():
    found = blocks("malformed")
    assert len(found) >= 2
    for block in found:
        with pytest.raises(MalformedRefusal):
            Refusal.from_wire(json.loads(block))


def test_every_result_example_is_a_complete_refusal_whose_text_agrees():
    found = blocks("result")
    assert len(found) >= 3
    for block in found:
        result = json.loads(block)
        assert result["resultType"] == "complete"
        assert result["isError"] is True
        refusal = Refusal.from_wire(result["_meta"]["dev.anip/refusal"])
        [content] = result["content"]
        assert content["type"] == "text"
        assert content["text"].endswith(refusal.text())


def control_characters_named_in_spec() -> list[str]:
    text = SPEC.read_text(encoding="utf-8")
    [para] = [line for line in text.splitlines() if line.startswith("A control character here is")]
    chars: list[str] = []
    for start, end in re.findall(r"U\+([0-9A-F]{4})(?: to U\+([0-9A-F]{4}))?", para):
        lo, hi = int(start, 16), int(end or start, 16)
        chars.extend(chr(c) for c in range(lo, hi + 1))
    return chars


def test_every_control_character_named_in_the_spec_is_rejected():
    chars = control_characters_named_in_spec()
    assert {"\n", "\u0085", " ", " ", "‮", "⁩"} <= set(chars)
    base = {"type": "t", "action": "request_approval", "recoveryClass": "approve_then_retry"}
    for char in chars:
        with pytest.raises(MalformedRefusal):
            Refusal.from_wire({**base, "grantableBy": f"role:x{char}"})
