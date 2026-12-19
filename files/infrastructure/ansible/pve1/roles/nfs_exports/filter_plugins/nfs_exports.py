"""Compare pve1's export declarations with the effective options from exportfs -s."""

import re

from ansible.errors import AnsibleFilterError


# exportfs -s prints these defaults even when omitted from /etc/exports.
# Each row starts with the default, followed by options that override it.
OPTION_GROUPS = (
    ("ro", "rw"),
    ("sync", "async"),
    ("wdelay", "no_wdelay"),
    ("hide", "nohide"),
    ("no_subtree_check", "subtree_check"),
    ("secure", "insecure"),
    ("root_squash", "no_root_squash"),
    ("no_all_squash", "all_squash"),
)
OPTION_KEYS = {option: group[0] for group in OPTION_GROUPS for option in group}
LIVE_ENTRY = re.compile(r"(?P<path>.+?)\s+(?P<client>[^\s()]+)\((?P<options>[^()]*)\)")


def option_list(options):
    return [option.strip() for option in options.split(",") if option.strip()]


def effective_options(options):
    effective = {group[0]: group[0] for group in OPTION_GROUPS}
    effective["sec"] = "sec=sys"
    for option in options:
        name = option.split("=", 1)[0]
        effective[OPTION_KEYS.get(name, name)] = option
    return effective.values()


def entry(path, client, options):
    return f"{path} {client}({','.join(options)})"


def desired_set(exports):
    entries = []
    seen = set()
    for export in exports:
        path = export["path"]
        for client in export["clients"]:
            address = client["client"]
            if (path, address) in seen:
                raise AnsibleFilterError(f"Duplicate NFS declaration for {path} {address}")
            seen.add((path, address))
            options = option_list(client["options"])
            if sum(option.startswith("sec=") for option in options) > 1:
                raise AnsibleFilterError(f"Multiple sec= clauses are unsupported for {path} {address}")
            entries.append(entry(path, address, sorted(effective_options(options))))
    return sorted(entries)


def live_set(lines):
    entries = set()
    for line in lines:
        if not line.strip():
            continue
        match = LIVE_ENTRY.fullmatch(line.strip())
        if match is None:
            raise AnsibleFilterError(f"Cannot parse exportfs -s line: {line!r}")
        options = option_list(match["options"])
        # Keep flavor-specific option order visible if a live entry has multiple sec= clauses.
        if sum(option.startswith("sec=") for option in options) <= 1:
            options = sorted(set(options))
        entries.add(entry(match["path"], match["client"], options))
    return sorted(entries)


class FilterModule:
    def filters(self):
        return {
            "nfs_exports_desired_set": desired_set,
            "nfs_exports_live_set": live_set,
        }
