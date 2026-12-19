"""Read the branch string and mount options from mergerfs argv in procfs."""

import json
import os
import sys
from pathlib import Path


def parse_cmdline(cmdline, target):
    argv = os.fsdecode(cmdline.rstrip(b"\0")).split("\0")
    if os.path.basename(argv[0]) not in {"mergerfs", "mount.mergerfs"}:
        return None

    positional = []
    options = []
    args = iter(argv[1:])
    for arg in args:
        if arg == "-o":
            options.extend(next(args, "").split(","))
        elif arg.startswith("-o"):
            options.extend(arg[2:].split(","))
        elif arg.startswith("-"):
            options.append(arg)
        else:
            positional.append(arg)

    if len(positional) == 2 and positional[1] == target:
        return {"branches": positional[0], "options": options}
    return None


def read_processes(proc, target):
    matches = []
    for process in proc.glob("[0-9]*"):
        try:
            if (process / "comm").read_text(errors="replace").strip() not in {"mergerfs", "mount.mergerfs"}:
                continue
            match = parse_cmdline((process / "cmdline").read_bytes(), target)
        except (FileNotFoundError, ProcessLookupError):
            # Processes may exit while procfs is being scanned.
            continue
        if match is not None:
            matches.append(match)
    return matches


if __name__ == "__main__":
    print(json.dumps(read_processes(Path("/proc"), sys.argv[1])))
