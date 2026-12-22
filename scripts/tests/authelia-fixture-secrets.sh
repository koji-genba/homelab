#!/bin/sh
# Write synthetic Authelia secret files shared by the Authelia and gate checks.
# Usage: authelia-fixture-secrets.sh DIRECTORY IMAGE CONTAINER_NAME
# Each client has its own plaintext, fixture-<client_id>, so swapped digests fail.
set -eu

directory=$1
docker run --rm --name "$3" --network none --memory 1g "$2" sh -ec '
  digest() { authelia crypto hash generate "$@" | sed -n "s/^Digest: //p" | tr -d "\n"; }
  umask 022
  mkdir /tmp/out
  cd /tmp/out
  printf "%064d" 0 >session-secret
  printf "%064d" 1 >storage-encryption-key
  printf "%064d" 2 >oidc-hmac-secret
  printf 11811811-8118-4118-8118-118118118118 >oidc-subject
  authelia crypto pair rsa generate --bits 2048 --directory /tmp >/dev/null
  cat /tmp/private.pem >oidc-jwks.pem
  for client in open-webui proxmox hermes; do
    digest pbkdf2 --variant sha512 --password "fixture-$client" >"$client-client-secret-hash"
  done
  password=$(digest argon2 --password fixture-password)
  printf "users:\n" >users.yml
  for user in fixture:admins outsider:guests; do
    printf "  %s:\n    displayname: Fixture\n    password: %s\n    email: %s@example.invalid\n    groups: [%s]\n" \
      "${user%:*}" "$password" "${user%:*}" "${user#*:}" >>users.yml
  done
  tar -cf - .
' | tar -xf - -C "$directory"
chmod 755 "$directory"
for name in session-secret storage-encryption-key oidc-hmac-secret oidc-jwks.pem oidc-subject users.yml \
  open-webui-client-secret-hash proxmox-client-secret-hash hermes-client-secret-hash; do
  test -s "$directory/$name" || { echo "synthetic Authelia secret is empty: $name" >&2; exit 1; }
done
