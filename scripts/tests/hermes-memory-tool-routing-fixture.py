#!/usr/bin/env python3
"""Check offline that memory provider tools are routed as they stand after initialize().

Run from the repo root after building homelab-hermes-agent:tool-routing-test:
  docker run --rm -i --network none --entrypoint python \
    homelab-hermes-agent:tool-routing-test - < scripts/tests/hermes-memory-tool-routing-fixture.py
"""

import json
import os
from pathlib import Path
import tempfile

# Set before Hermes is imported: the bundled provider reads its config from here.
HOME = tempfile.mkdtemp(prefix="tool-routing-")
os.environ["HERMES_HOME"] = HOME

from agent.memory_manager import MemoryManager
from agent.memory_provider import MemoryProvider
from plugins.memory import load_memory_provider
from toolsets import _HERMES_CORE_TOOLS


class Provider(MemoryProvider):
    """Offers ``before`` until initialize(), then ``after``."""

    def __init__(self, name, before, after):
        self._name, self._tools, self._after = name, before, after

    @property
    def name(self):
        return self._name

    def is_available(self):
        return True

    def initialize(self, session_id, **kwargs):
        self._tools = self._after

    def get_tool_schemas(self):
        return [{"name": tool, "description": tool, "parameters": {"type": "object"}} for tool in self._tools]

    def handle_tool_call(self, tool_name, args, **kwargs):
        return json.dumps({"by": self._name, "tool": tool_name})


def manager(*providers):
    result = MemoryManager()
    for provider in providers:
        result.add_provider(provider)
    result.initialize_all(session_id="fixture", hermes_home=HOME, platform="cli")
    return result


def offered(memory):
    return {schema["name"] for schema in memory.get_all_tool_schemas()}


def main():
    memory = manager(Provider("external", ["kept", "removed"], ["kept", "added"]))
    assert memory.has_tool("added"), "A tool that initialize() adds is not routed"
    for tool in ("kept", "added"):
        assert json.loads(memory.handle_tool_call(tool, {})) == {"by": "external", "tool": tool}
    print("PASS: a tool added by initialize() can be called")

    assert not memory.has_tool("removed"), "A tool that initialize() removes is still routed"
    assert "error" in json.loads(memory.handle_tool_call("removed", {}))
    assert memory.get_all_tool_names() == offered(memory)
    print("PASS: a tool removed by initialize() is gone, and routing matches what the model is offered")

    core = sorted(_HERMES_CORE_TOOLS)[0]
    memory = manager(Provider("external", [], [core, "own"]))
    assert memory.get_all_tool_names() == {"own"}, memory.get_all_tool_names()
    print("PASS: a core tool name is never routed to a provider")

    # Hermes accepts the built-in provider plus one external provider.
    memory = manager(Provider("builtin", [], ["shared"]), Provider("external", [], ["shared", "own"]))
    assert json.loads(memory.handle_tool_call("shared", {}))["by"] == "builtin"
    assert json.loads(memory.handle_tool_call("own", {}))["by"] == "external"
    print("PASS: the first registered provider keeps a shared tool name")

    # initialize() makes no request in this mode; the port is closed in case that changes.
    config = Path(HOME, "hindsight/config.json")
    config.parent.mkdir()
    for enabled in (True, False):
        config.write_text(json.dumps({
            "mode": "local_external", "api_url": "http://127.0.0.1:9", "bank_id": "fixture",
            "page_tools": True, "page_create_tool": enabled,
        }))
        provider = load_memory_provider("hindsight", register_skills=False)
        assert provider is not None and provider.is_available()
        memory = manager(provider)
        assert memory.has_tool("hindsight_create_page") is enabled, (enabled, memory.get_all_tool_names())
        assert memory.has_tool("hindsight_recall")
        assert memory.get_all_tool_names() == offered(memory)
        provider.shutdown()
    print("PASS: hindsight_create_page is routed exactly when page_create_tool is on")


if __name__ == "__main__":
    main()
