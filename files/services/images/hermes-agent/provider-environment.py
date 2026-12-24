"""Add the bundled Hindsight provider to the image's venv through Hermes' package manager (PM).

Build-only. The provider's own pyproject.toml is the dependency declaration: PM turns the
provider into a workspace member beside Hermes core, exactly as it does for an installed plugin,
and `uv sync --frozen` installs that workspace from the committed, hash-pinned uv.lock.

  lock <file>     resolve the workspace, seeded with core's uv.lock, and write the lock
  install <file>  sync /opt/hermes/.venv to the lock, then record PM's stamp for that selection

Both fail when a package that the base image ships would change version. This uses PM internals
(not only the names pm exports), so re-check it whenever the pinned base moves.
"""

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from pm.environment import managed_environment
from pm.lock import Facts
from pm.packages import Venv
from pm.paths import facts_path, repo_root
from pm.workspace import _generate_pyproject

ROOT = repo_root()
VENV = ROOT / ".venv"
PROVIDER = ROOT / "plugins/memory/hindsight"


def installed() -> dict[str, str]:
    """Versions in the venv, read by a fresh interpreter (no shared metadata cache)."""
    return json.loads(subprocess.check_output([
        str(VENV / "bin/python"), "-c",
        "import json, re; from importlib.metadata import distributions; "
        "print(json.dumps({re.sub(r'[-_.]+', '-', d.metadata['Name']).lower(): d.version "
        "for d in distributions()}))",
    ], cwd="/", text=True))


def locked(lock: Path) -> dict[str, set[str]]:
    """Every version the lock holds per package; core forks a few names by platform."""
    import tomllib

    versions: dict[str, set[str]] = {}
    for package in tomllib.loads(lock.read_text(encoding="utf-8")).get("package", []):
        if "version" in package:
            versions.setdefault(re.sub(r"[-_.]+", "-", package["name"]).lower(), set()).add(package["version"])
    return versions


def main(operation: str, lock: Path) -> None:
    facts = Facts(facts_path(), strict=True)
    extras = facts.get("venv")["extras"]  # what the base image recorded for its own build
    before = installed()
    with tempfile.TemporaryDirectory(prefix="hindsight-workspace-") as scratch:
        scratch = Path(scratch)
        workspace = scratch / "workspace"
        environment = managed_environment(VENV, cache=scratch / "cache", explicit=True, output=sys.stderr)
        _generate_pyproject([PROVIDER], workspace, source=ROOT, python=environment.python, extras=extras)
        if operation == "lock":
            shutil.copyfile(ROOT / "uv.lock", workspace / "uv.lock")
            environment.lock(workspace)
        else:
            shutil.copyfile(lock, workspace / "uv.lock")
            # Refuse a lock that no longer matches core's or the provider's declarations.
            environment.check_lock(workspace)
        pins = locked(workspace / "uv.lock")
        moved = {name: (version, sorted(pins.get(name, ()))) for name, version in before.items()
                 if name != "hermes-agent" and version not in pins.get(name, ())}
        if moved:
            raise RuntimeError(f"Lock would change packages of the base image: {moved}")
        if operation == "lock":
            shutil.copyfile(workspace / "uv.lock", lock)
            return
        # The image binds Hermes itself from source (docker.build_agent), so never install the project.
        environment.sync(workspace, extras=extras, frozen=True, no_install_project=True)
        environment.check(workspace / "uv.lock")
    after = installed()
    changed = {name: (version, after.get(name)) for name, version in before.items() if after.get(name) != version}
    if changed:
        raise RuntimeError(f"Packages of the base image changed: {changed}")
    # Same record the base build writes (pm.build_env --record-selection), with the provider as a member.
    facts.record_state("venv", Venv(ROOT).expected_stamp(extras, plugin_dirs=[PROVIDER]), extras)
    facts_path().chmod(0o644)  # PM writes it private; the hermes user reads it
    print(f"PASS: kept {len(before)} packages, added {sorted(set(after) - set(before))}")


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
