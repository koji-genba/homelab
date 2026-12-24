#!/usr/bin/env python3
"""Inspect the built Hermes image without network access."""

from importlib.metadata import version
import inspect
from pathlib import Path
import sys
from unittest.mock import patch

import hindsight_client
from plugins.memory import import_provider_module, load_memory_provider


assert sys.version_info[:2] == (3, 14), sys.version
assert version("hindsight-client") == version("hindsight-embed") == "1.4.1"
module = import_provider_module("hindsight")
assert module is not None
with patch.object(module, "register", wraps=module.register) as register:
    provider = load_memory_provider("hindsight", register_skills=False)
    assert provider is not None, "Failed to register the Hindsight provider"
    register.assert_called_once()
assert provider.__class__.__module__ == module.__name__
print("PASS: Python 3.14 / hindsight-client and hindsight-embed 1.4.1 / provider import and registration")

import pm
from hermes_cli.memory_setup import memory_provider_dependency_inputs
from hermes_cli.web_server_memory import _memory_provider_setup_info
from plugins.memory import find_provider_dir

# What GET /api/memory uses to call the provider installed: PM's stamp must match this image.
assert find_provider_dir("hindsight") == Path("/opt/hermes/plugins/memory/hindsight")
_, inputs = memory_provider_dependency_inputs("hindsight")
assert inputs and pm.venv_is_current(**inputs), "PM stamp does not match the bundled provider"
assert _memory_provider_setup_info("hindsight")["dependencies_installed"] is True
print("PASS: PM stamp matches the bundled provider")

bundle = Path("/opt/hermes/apps/desktop/dist-webapp")
assert (bundle / "index.html").is_file()
assert any((bundle / "assets").glob("*.js"))
print("PASS: Webapp index.html and JavaScript bundle")

from gateway.media_fetch import _active_remote_env, fetch_remote_media
from gateway.platforms.base import _validated_delivery_path

assert "session_key" in inspect.signature(_active_remote_env).parameters
assert "session_key" in inspect.signature(fetch_remote_media).parameters
assert "session_key=session_key" in inspect.getsource(_validated_delivery_path)
print("PASS: remote MEDIA patch arguments and calls")
