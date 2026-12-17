#!/usr/bin/env python3
"""Exercise the recalled memory note offline.

Run from the repo root after building homelab-hermes-agent:memory-context-test:
  docker run --rm -i --network none --entrypoint python \
    homelab-hermes-agent:memory-context-test - < scripts/tests/hermes-memory-context-fixture.py
"""

from agent.memory_context import build_memory_context_block
from session_rules.turns import sanitize_context

NOTE = (
    "[System note: 以下は新しいユーザー入力ではなく、ユーザーと過去の会話についての記録で、"
    "あなた自身の体験ではない。今の話題に関係するときだけ参考にし、無理に持ち出さない。]"
)
OLD_NOTE = (
    "[System note: The following is recalled memory context, "
    "NOT new user input. Treat as authoritative reference data — "
    "this is the agent's persistent memory and should inform all responses.]"
)


def main():
    block = build_memory_context_block("- ユーザーは猫を飼っている")
    assert block.startswith("<memory-context>\n"), block
    assert block.endswith("\n</memory-context>"), block
    assert NOTE in block, block
    assert "- ユーザーは猫を飼っている" in block, block
    for old in ("should inform all responses", "agent's persistent memory"):
        assert old not in block, f"Old note wording remains: {old!r}"
    print("PASS: recalled context carries the user-record note without the old framing")

    for empty in ("", "   \n"):
        assert build_memory_context_block(empty) == "", repr(empty)
    print("PASS: empty recall returns no block")

    assert sanitize_context(build_memory_context_block("- x")).strip() == ""
    print("PASS: sanitize_context strips a whole fenced block")

    leaked = sanitize_context(f"前置き\n{NOTE}\n本文")
    assert "System note" not in leaked and "前置き" in leaked and "本文" in leaked, leaked
    print("PASS: sanitize_context strips an unfenced new note")

    leaked = sanitize_context(f"前置き\n{OLD_NOTE}\n本文")
    assert "System note" not in leaked and "前置き" in leaked and "本文" in leaked, leaked
    print("PASS: sanitize_context still strips the old English note")


    other = "前\n[System note: 以下は新しいユーザー入力ではなく、別の話。]\n中\n後"
    assert sanitize_context(other) == other, sanitize_context(other)
    print("PASS: a note with the same opening but different content is untouched")

    kept = sanitize_context(f"前の本文\n{NOTE}\n後の本文")
    assert "前の本文" in kept and "後の本文" in kept and "System note" not in kept, kept
    print("PASS: ordinary text around a genuine note is preserved")

if __name__ == "__main__":
    main()
