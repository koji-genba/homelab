#!/bin/sh
set -eu

repo_root=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
compose="$repo_root/files/services/compose/authelia/compose.yaml"
image=$(awk '$1 == "image:" {print $2}' "$compose")
# Use the environment Compose really sets, so a missing variable fails here.
environment=$(awk '$1 ~ /^AUTHELIA_.*:$/ {sub(/:$/, "", $1); printf "-e %s=%s ", $1, $2}' "$compose")
fixture=$(mktemp -d)
container="${HOMELAB_TEST_PREFIX:-homelab-}authelia-config-$$"
created=false
cleanup() {
  if test "$created" = true; then docker rm -f "$container" >/dev/null; fi
  rm -rf "$fixture"
}
trap cleanup EXIT
trap 'exit 1' INT TERM
# Synthetic inputs only. Only a loopback port is published for the login checks.
"$repo_root/scripts/tests/authelia-fixture-secrets.sh" "$fixture" "$image" "$container-secrets"
run() {
  # shellcheck disable=SC2086 # Compose variable names and paths have no spaces.
  docker run --memory 1g \
    --user 10003:10003 --read-only --cap-drop ALL --security-opt no-new-privileges:true \
    --tmpfs /tmp:uid=10003,gid=10003,mode=1777,size=64m \
    --tmpfs /data:uid=10003,gid=10003,mode=0700,size=64m \
    --mount "type=bind,src=$repo_root/files/services/compose/authelia/config,dst=/config,readonly" \
    --mount "type=bind,src=$fixture,dst=/run/secrets/authelia,readonly" \
    $environment "$@"
}
validation=$(run --rm --network none --name "$container-validate" "$image" authelia config validate --config /config/configuration.yml --config.experimental.filters template) || {
  printf '%s\n' "$validation"
  exit 1
}
printf '%s\n' "$validation"
# A misspelled AUTHELIA_* name is only a warning and would leave the secret unset.
case "$validation" in *"not expected"*) exit 1 ;; esac
created=true
run -d --name "$container" -p 127.0.0.1::9091 "$image" authelia --config /config/configuration.yml --config.experimental.filters template >/dev/null
ready=false
attempt=0
while test "$attempt" -lt 60; do
  attempt=$((attempt + 1))
  if docker exec "$container" wget -q -O /dev/null http://127.0.0.1:9091/api/health; then ready=true; break; fi
  test "$(docker inspect -f '{{.State.Running}}' "$container")" = true || break
  sleep 1
done
test "$ready" = true || { docker logs "$container"; exit 1; }
port=$(docker port "$container" 9091/tcp)
python3 "$repo_root/scripts/tests/authelia-config-check.py" "${port##*:}" "$fixture" || { docker logs --tail 25 "$container"; exit 1; }
