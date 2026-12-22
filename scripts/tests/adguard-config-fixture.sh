#!/bin/sh
set -eu

# Render the Ansible-owned runtime template with non-secret fixture values,
# then run the exact v0.107.79 --check-config path when that image is present.
# The fixture never writes into the repository or the runtime directory.
repo_root=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
fixture=$(mktemp -d)
cleanup() { rm -rf "$fixture"; }
trap cleanup EXIT INT TERM

python3 - "$repo_root" "$fixture/AdGuardHome.yaml" <<'PY'
import json
import pathlib
import sys

try:
    import yaml
    from jinja2 import Environment, FileSystemLoader, StrictUndefined
except ImportError as exc:
    raise SystemExit(f"fixture requires Python Jinja2 and PyYAML: {exc}")

root = pathlib.Path(sys.argv[1])
destination = pathlib.Path(sys.argv[2])
template_dir = root / "files/infrastructure/ansible/apps/roles/secrets/templates"
playbook_dir = root / "files/infrastructure/ansible/apps"

def lookup(kind, path):
    if kind != "file":
        raise ValueError(f"unsupported lookup: {kind}")
    return pathlib.Path(path).read_text(encoding="utf-8")

def quote(value):
    return json.dumps(str(value))

def as_bool(value):
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)

env = Environment(loader=FileSystemLoader(str(template_dir)), undefined=StrictUndefined,
                  keep_trailing_newline=True)
env.globals.update(lookup=lookup, playbook_dir=str(playbook_dir))
env.filters["quote"] = quote
env.filters["bool"] = as_bool
context = {
    "network_migration_complete": False,
    "internal_records_use_tailnet_ip": False,
    "apps_tailnet_ip": "100.86.147.127",
    "legacy_ldaps_ip": "192.168.11.102",
    "secrets_runtime": {
        "adguard": {
            "username": "fixture-admin",
            "password_hash": "$2a$10$N9qo8uLOickgnaf2ZMRZoMyeIjZAgcfl7p92ldGxad68LJZdL17hu",
        }
    },
}
template = env.get_template("AdGuardHome.yaml.j2")
rendered = template.render(**context)
parsed = yaml.safe_load(rendered)
assert parsed["schema_version"] == 34
assert parsed["http"]["doh"]["routes"]
assert parsed["dns"]["anonymize_client_ip"] is False
assert parsed["dns"]["use_http3_upstreams"] is False
assert "use_http3_upstream" not in parsed["dns"]
assert "anonymize_client_ip" not in parsed["querylog"]
assert parsed["dns"]["enable_dnssec"] is True
assert parsed["dns"]["cache_optimistic_answer_ttl"] == "30s"
assert parsed["dns"]["cache_optimistic_max_age"] == "12h"
assert all(item["enabled"] for item in parsed["filtering"]["rewrites"])
expected_filters = [
    "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@main/adblock/pro.txt",
    "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@main/adblock/tif.txt",
    "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@main/adblock/doh-vpn-proxy-bypass.txt",
    "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@main/adblock/dyndns.txt",
    "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@main/adblock/hoster.txt",
    "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@main/adblock/urlshortener.txt",
]
assert [item["url"] for item in parsed["filters"]] == expected_filters
assert [item["id"] for item in parsed["filters"]] == list(range(1, 7))
assert len({item["name"] for item in parsed["filters"]}) == len(parsed["filters"])
assert parsed["user_rules"] == ["@@||t.co^", "@@||tailscale.com^", "@@||hf.co^"]
service_names = {
    "staging.kojigenba-srv.com",
    "prod.kojigenba-srv.com",
    "samba.kojigenba-srv.com",
    "staging.stashpad.kojigenba-srv.com",
    "prod.stashpad.kojigenba-srv.com",
    "sillytavern.kojigenba-srv.com",
    "openwebui.kojigenba-srv.com",
    "searxng.kojigenba-srv.com",
    "mcp-searxng.kojigenba-srv.com",
    "sparkdash.kojigenba-srv.com",
    "hermes.kojigenba-srv.com",
    "elastiflow.kojigenba-srv.com",
    "dns.kojigenba-srv.com",
    "auth.kojigenba-srv.com",
    "hf-downloader.kojigenba-srv.com",
    "homepage.kojigenba-srv.com",
    "status.kojigenba-srv.com",
}
for migrated, gate, expected_web, expected_smb in (
    (False, False, "192.168.11.100", "192.168.11.103"),
    (True, False, "192.168.10.101", "192.168.10.101"),
    (True, True, "100.86.147.127", "100.86.147.127"),
):
    context.update(network_migration_complete=migrated,
                   internal_records_use_tailnet_ip=gate)
    rewrites = {item["domain"]: item["answer"] for item in yaml.safe_load(
        template.render(**context))["filtering"]["rewrites"]}
    assert rewrites["dnsTestRecord.kojigenba-srv.com"] == "192.168.63.254"
    assert set(rewrites) == service_names | {"dnsTestRecord.kojigenba-srv.com"}
    for name in service_names:
        assert rewrites[name] == (expected_smb if name.startswith("samba.") else expected_web)
destination.write_text(rendered, encoding="utf-8")
PY

"$repo_root/scripts/adguard-config-check.sh" "$fixture/AdGuardHome.yaml"
echo "AdGuard schema-34 fixture: ok"
