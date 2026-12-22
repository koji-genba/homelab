#!/bin/sh
set -eu

repo_root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
tmp_dir=$(mktemp -d)
trap 'rm -rf "$tmp_dir"' EXIT INT TERM
mkdir -p "$tmp_dir/secrets" "$tmp_dir/data"
: >"$tmp_dir/secrets/edge.env"
: >"$tmp_dir/secrets/gatus.env"
: >"$tmp_dir/secrets/open-webui.env"
mkdir -p "$tmp_dir/secrets/authelia"
for name in session-secret storage-encryption-key oidc-hmac-secret oidc-jwks.pem oidc-subject users.yml open-webui-client-secret-hash proxmox-client-secret-hash hermes-client-secret-hash; do
  printf '%s\n' fixture-only >"$tmp_dir/secrets/authelia/$name"
done
: >"$tmp_dir/secrets/sillytavern.env"
: >"$tmp_dir/secrets/healthchecks.env"
: >"$tmp_dir/secrets/searxng.env"
printf '%s\n' SPARKDASH_TOKEN=fixture-only >"$tmp_dir/secrets/sparkdash.env"
mkdir -p "$tmp_dir/secrets/sparkdash-ssh"
mkdir -p "$tmp_dir/secrets/samba"
: >"$tmp_dir/secrets/samba/koji-genba-password"

cat >"$tmp_dir/env" <<EOF
SECRETS_DIR=$tmp_dir/secrets
ADGUARD_CONFIG_DIR=$tmp_dir/adguard
ACME_EMAIL=operator@example.invalid
GATUS_BASIC_AUTH_USER=operator
CADDY_TRUSTED_NETWORKS=192.168.10.0/24 192.168.11.0/24 192.168.20.0/24 100.64.0.0/10
APPS_TAILNET_IP=100.64.0.101
EDGE_BIND_IP=0.0.0.0
DNS_BIND_IP=0.0.0.0
SMB_BIND_IP=0.0.0.0
SHARED_MOUNT_PATH=$tmp_dir/data
SHARED_HDD_MOUNT_PATH=$tmp_dir/data
ARCHIVE_MOUNT_PATH=$tmp_dir/data
AI_MOUNT_PATH=$tmp_dir/data
SCRATCH_MOUNT_PATH=$tmp_dir/data
HERMES_SHARE_MOUNT_PATH=$tmp_dir/data
STASHPAD_MEDIA_MOUNT_PATH=$tmp_dir/data
STASHPAD_DATA_PATH=$tmp_dir/data
STASHPAD_STAGING_DATA_PATH=$tmp_dir/data
SILLYTAVERN_DATA_PATH=$tmp_dir/data
OPEN_WEBUI_DATA_PATH=$tmp_dir/data
EOF
mkdir -p "$tmp_dir/adguard"

find "$repo_root/files/services/compose" -mindepth 2 -maxdepth 2 -name compose.yaml -print >"$tmp_dir/compose-files"
test -s "$tmp_dir/compose-files" || {
  echo "no Compose definitions found; nothing to validate" >&2
  exit 1
}
while IFS= read -r file; do
  project=$(basename "$(dirname "$file")")
  echo "checking $project"
  docker compose --project-name "lint-$project" --env-file "$tmp_dir/env" \
    --file "$file" config --quiet
  images=$(docker compose --project-name "lint-$project" --env-file "$tmp_dir/env" \
    --file "$file" config --images)
  test -n "$images" || { echo "no image resolved for $project" >&2; exit 1; }
  bad_images=$(printf '%s\n' "$images" | grep -Ev '^.+@sha256:[0-9a-fA-F]{64}$' || true)
  test -z "$bad_images" || {
    echo "all images must be immutable digests ($project)" >&2
    exit 1
  }
done <"$tmp_dir/compose-files"
