#!/usr/bin/env python3
"""Check offline how long automatic recall waits for an external memory provider.

Run from the repo root after building homelab-hermes-agent:prefetch-timeout-test:
  docker run --rm -i --network none --entrypoint python \
    homelab-hermes-agent:prefetch-timeout-test - < scripts/tests/hermes-prefetch-timeout-fixture.py
"""

import os
import tempfile
import threading
import time

# Set before Hermes is imported, so no config outside this run is read.
os.environ["HERMES_HOME"] = tempfile.mkdtemp(prefix="prefetch-timeout-")

from agent.memory_manager import MemoryManager
from agent.memory_provider import MemoryProvider

# Just above the 8.1-8.6 seconds that the slowest conversation recalls took.
SLOW_RECALL_S = 9.0


class Provider(MemoryProvider):
    """Answers prefetch() once ``release`` is set, or after ``delay`` seconds."""

    def __init__(self, name, delay):
        self._name, self._delay = name, delay
        self.release = threading.Event()

    @property
    def name(self):
        return self._name

    def is_available(self):
        return True

    def initialize(self, session_id, **kwargs):
        pass

    def get_tool_schemas(self):
        return []

    def prefetch(self, query, *, session_id=""):
        self.release.wait(self._delay)
        return f"recalled by {self._name}"


def recall(provider, **options):
    memory = MemoryManager(**options)
    memory.add_provider(provider)
    started = time.monotonic()
    result = memory.prefetch_all("what did we decide?", session_id="fixture")
    return result, time.monotonic() - started


def main():
    result, elapsed = recall(Provider("slow", SLOW_RECALL_S))
    assert result == "recalled by slow", f"A {SLOW_RECALL_S:.0f}s recall was dropped after {elapsed:.1f}s: {result!r}"
    print(f"PASS: by default a {SLOW_RECALL_S:.0f}s recall is kept")

    provider = Provider("stuck", 30.0)
    try:
        result, elapsed = recall(provider, external_prefetch_timeout=0.5)
    finally:
        # Let the abandoned call return, so no thread outlives the check.
        provider.release.set()
        for thread in threading.enumerate():
            if thread.name == "memory-prefetch-stuck":
                thread.join(5)
                assert not thread.is_alive(), "The abandoned prefetch thread did not finish"
    assert result == "", result
    assert elapsed < 5, f"The 0.5s limit was not applied: {elapsed:.1f}s"
    print("PASS: a provider slower than the given limit is cut off with an empty result")


if __name__ == "__main__":
    main()
