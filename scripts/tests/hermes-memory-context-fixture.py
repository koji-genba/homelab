#!/usr/bin/env python3
"""Exercise the recalled memory note offline.

Run from the repo root after building homelab-hermes-agent:memory-context-test:
  docker run --rm -i --network none --entrypoint python \
    homelab-hermes-agent:memory-context-test - < scripts/tests/hermes-memory-context-fixture.py
"""

from agent.memory_context import build_memory_context_block

NOTE = (
    "[System note: 以下はユーザーと過去の会話についての記録で、あなた自身の体験ではない。"
    "今の話題に関係するときだけ参考にし、無理に持ち出さない。]"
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


if __name__ == "__main__":
    main()
