#!/bin/sh
set -eu

repo_root=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
image=$(awk '$1 == "image:" {print $2}' "$repo_root/files/services/compose/authelia/compose.yaml")
fixture=$(mktemp -d)
container="${HOMELAB_TEST_PREFIX:-homelab-}authelia-config-$$"
created=false
cleanup() {
  if test "$created" = true; then docker rm -f "$container" >/dev/null; fi
  rm -rf "$fixture"
}
trap cleanup EXIT
trap 'exit 1' INT TERM
# Synthetic inputs only. Network none keeps all requests inside the container.
chmod 755 "$fixture"
printf '%064d' 0 >"$fixture/session-secret"
printf '%064d' 1 >"$fixture/storage-encryption-key"
hash=$(docker run --rm --name "$container-hash" --network none --memory 1g "$image" \
  authelia crypto hash generate argon2 --password fixture-password | awk '$1 == "Digest:" {print $2}')
cat >"$fixture/users.yml" <<YAML
users:
  fixture:
    displayname: Fixture
    password: $hash
    email: fixture@example.invalid
    groups: [admins]
YAML
run() {
  docker run --network none --memory 1g \
    --user 10003:10003 --read-only --cap-drop ALL --security-opt no-new-privileges:true \
    --tmpfs /tmp:uid=10003,gid=10003,mode=1777,size=64m \
    --tmpfs /data:uid=10003,gid=10003,mode=0700,size=64m \
    --mount "type=bind,src=$repo_root/files/services/compose/authelia/config,dst=/config,readonly" \
    --mount "type=bind,src=$fixture,dst=/run/secrets/authelia,readonly" \
    -e AUTHELIA_SESSION_SECRET_FILE=/run/secrets/authelia/session-secret \
    -e AUTHELIA_STORAGE_ENCRYPTION_KEY_FILE=/run/secrets/authelia/storage-encryption-key "$@"
}
run --rm --name "$container-validate" "$image" authelia config validate --config /config/configuration.yml --config.experimental.filters template
run -d --name "$container" "$image" authelia --config /config/configuration.yml --config.experimental.filters template >/dev/null
created=true
ready=false
attempt=0
while test "$attempt" -lt 60; do
  attempt=$((attempt + 1))
  if docker exec "$container" wget -q -O /dev/null http://127.0.0.1:9091/api/health; then ready=true; break; fi
  sleep 1
done
test "$ready" = true || { docker logs "$container"; exit 1; }
docker exec "$container" sh -ec '
  headers=$(wget -S -O /tmp/login.json \
    --header "Host: auth.kojigenba-srv.com" --header "X-Forwarded-Proto: https" \
    --header "Content-Type: application/json" \
    --post-data '\''{"username":"fixture","password":"fixture-password","keepMeLoggedIn":false,"targetURL":"https://homepage.kojigenba-srv.com/"}'\'' \
    http://127.0.0.1:9091/api/firstfactor 2>&1)
  cookie=$(printf "%s\n" "$headers" | sed -n "s/.*[Ss]et-[Cc]ookie: \([^;]*\).*/\1/p" | head -n 1)
  test -n "$cookie"
  wget -q -O /tmp/configuration.json --header "Cookie: $cookie" \
    --header "Host: auth.kojigenba-srv.com" --header "X-Forwarded-Proto: https" \
    http://127.0.0.1:9091/api/configuration
'
docker exec "$container" cat /tmp/login.json >"$fixture/login.json"
docker exec "$container" cat /tmp/configuration.json >"$fixture/configuration.json"
python3 - "$fixture" <<'PY'
import json
from pathlib import Path
import sys
root = Path(sys.argv[1])
assert json.loads((root / 'login.json').read_text())['status'] == 'OK'
config = json.loads((root / 'configuration.json').read_text())
assert 'webauthn' in config['data']['available_methods'], config
assert 'totp' not in config['data']['available_methods'], config
print('Authelia password login and WebAuthn enrollment methods: ok')
PY
