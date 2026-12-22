#!/bin/sh
set -eu

python3 <<'PY'
import os
import pathlib
import re
import shlex
import subprocess
import tempfile

root = pathlib.Path("files/infrastructure/ansible/apps/roles/compose/templates")
reconcile = (root / "homelab-app-reconcile.sh.j2").read_text()
rollback = (root / "homelab-rollback-app.sh.j2").read_text()

force_call = 'HOMELAB_FORCE_RECREATE=true /usr/local/sbin/homelab-compose-up "$project"'
assert force_call in reconcile
assert force_call in rollback

# Keep the existing retry and rollback work-item semantics intact.
assert 'printf \'%s %s\\n\' "$new_sha" "$project" >>"$pending"' in reconcile
assert 'mv "$pending_tmp" "$pending"' in rollback

projects = (
    "edge dns authelia samba stashpad-prod stashpad-staging sillytavern open-webui "
    "searxng sparkdash hf-downloader homepage monitoring"
).split()
up = (root / "homelab-compose-up.sh.j2").read_text()
# Keep every lifecycle registration aligned, including reverse shutdown order.
down = (root / "homelab-compose-down.sh.j2").read_text()
assert re.search(r'projects="([^"]+)"', down)[1].split() == list(reversed(projects))
def ordered_loop(source):
    match = re.search(r'^for project in (.+); do$', source, re.M)
    assert match, 'missing project loop'
    return match[1].split()


def rollback_projects(source):
    match = re.search(r'case "\$project" in\n\s+([^\n]+)\) ;;', source)
    assert match, 'missing rollback allow-list'
    return match[1].split('|')


def check_registrations(digest, deadman, vm_rollback, workstation_rollback):
    assert ordered_loop(digest) == projects, 'digest gate project order/set mismatch'
    assert ordered_loop(deadman) == projects, 'dead-man project order/set mismatch'
    for source in (vm_rollback, workstation_rollback):
        actual = rollback_projects(source)
        assert len(actual) == len(projects) and set(actual) == set(projects), 'rollback project set mismatch'


digest = pathlib.Path('files/infrastructure/ansible/apps/roles/compose/tasks/main.yml').read_text()
deadman = (root / 'healthchecks-ping.sh.j2').read_text()
# The Ansible shell body has indentation; the rendered helpers do not.
digest = '\n'.join(line.strip() for line in digest.splitlines())
registrations = [digest, deadman, rollback, pathlib.Path('scripts/rollback-app.sh').read_text()]
check_registrations(*registrations)
for index in range(len(registrations)):
    mutated = registrations.copy()
    mutated[index] = mutated[index].replace('authelia ', '').replace('authelia|', '')
    try:
        check_registrations(*mutated)
    except AssertionError:
        pass
    else:
        raise AssertionError(f'Authelia omission mutation escaped: {index}')
for project in projects:
    assert f'files/services/compose/{project}/*) add_project {project} ;;' in reconcile


with tempfile.TemporaryDirectory() as directory:
    tmp = pathlib.Path(directory)
    compose_root = tmp / "compose"
    for project in projects:
        project_dir = compose_root / project
        project_dir.mkdir(parents=True)
        (project_dir / "compose.yaml").touch()
    env_file = tmp / "compose.env"
    env_file.write_text("APPLICATION_CUTOVER_CONFIRMED=true\n")

    def executable(name, content):
        path = tmp / name
        path.write_text(content)
        path.chmod(0o755)
        return path

    guard = executable("mount-guard", """#!/bin/sh
set -eu
echo guard >>"$CALLS"
test "${FAIL_GUARD:-}" != yes
""")
    executable("docker", """#!/bin/sh
set -eu
if test "$*" = "network inspect homelab_frontend"; then
    echo network >>"$CALLS"
    test "${FAIL_NETWORK:-}" != yes
    exit
fi
test "$1 $2" = "compose --project-name"
test "$4" = --env-file
test "$6" = --file
project=${3#homelab-}
shift 7
case "$*" in
    'config --quiet') test "$project" != "${FAIL_CONFIG:-}" ;;
    'config --images')
        if test "$project" = "${BAD_DIGEST:-}"; then
            echo image:latest
        elif test "$project" = authelia; then
            printf 'authelia/authelia:4.39.28@sha256:%064d\n' 0
        else
            printf 'image@sha256:%064d\n' 0
        fi
        ;;
    'up -d --wait --wait-timeout 300'|'up -d --wait --wait-timeout 300 --force-recreate')
        printf '%s %s\n' "$project" "$*" >>"$CALLS"
        case " ${FAIL_UP:-} " in *" $project "*) exit 17 ;; esac
        ;;
    *) exit 98 ;;
esac
""")
    up = executable("compose-up", up.replace(
        "{{ compose_install_dir | quote }}", shlex.quote(directory)
    ).replace(
        "{{ compose_env_file | quote }}", shlex.quote(str(env_file))
    ).replace(
        "{{ compose_wait_timeout_seconds | default(120) | int }}", "300"
    ).replace("/usr/local/sbin/homelab-mount-guard", shlex.quote(str(guard))))
    calls = tmp / "calls"

    def run(project, expected_status, expected_calls, **settings):
        calls.write_text("")
        result = subprocess.run(
            [str(up), project],
            env={
                "PATH": f"{tmp}{os.pathsep}{os.defpath}",
                "HOMELAB_COMPOSE_ROOT": str(compose_root),
                "CALLS": str(calls),
                **settings,
            },
            capture_output=True,
            text=True,
        )
        assert result.returncode == expected_status, result
        assert calls.read_text().splitlines() == expected_calls, (calls.read_text(), result)
        return result.stderr

    command = "up -d --wait --wait-timeout 300"
    all_calls = ["guard", "network", *(f"{project} {command}" for project in projects)]
    run("all", 0, all_calls)
    run(
        "all", 0, [*all_calls[:2], *(f"{call} --force-recreate" for call in all_calls[2:])],
        HOMELAB_FORCE_RECREATE="true",
    )
    errors = run("all", 1, all_calls, FAIL_UP="searxng")
    assert errors.splitlines() == ["failed to start Compose project: searxng (exit 17)"], errors
    errors = run("all", 1, all_calls, FAIL_UP="edge searxng")
    assert errors.splitlines() == [
        f"failed to start Compose project: {project} (exit 17)" for project in ("edge", "searxng")
    ], errors
    run("all", 1, ["guard"], FAIL_GUARD="yes")
    run("all", 1, ["guard", "network"], FAIL_NETWORK="yes")
    before_searxng = all_calls[:2 + projects.index("searxng")]
    run("all", 1, before_searxng, FAIL_CONFIG="searxng")
    errors = run("all", 1, before_searxng, BAD_DIGEST="searxng")
    assert "all images must be immutable digests during cutover (searxng)" in errors, errors
    run("searxng", 0, ["guard", f"searxng {command}"])
    errors = run(
        "searxng", 17, ["guard", f"searxng {command} --force-recreate"],
        HOMELAB_FORCE_RECREATE="true", FAIL_UP="searxng",
    )
    assert not errors, errors
PY

echo "Compose startup and reconcile fixture: ok"
