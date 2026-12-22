"""Exercise the secret preflight locally, without SOPS or host changes."""
import base64
import copy
import ctypes
import ctypes.util
import hashlib
from pathlib import Path
import subprocess
import tempfile

import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

root = Path(__file__).resolve().parents[2]
role = root / 'files/infrastructure/ansible/apps/roles/secrets/tasks'
tasks = yaml.safe_load((role / 'validate.yml').read_text())
preflight = next(task for task in tasks if 'block' in task)
site = (role.parents[2] / 'site.yml').read_text()
assert site.index('roles/secrets/tasks/validate.yml') < site.index('ansible.builtin.systemd:')

secret = '0' * 64
salt = b'authelia-synthetic-salt'
b64 = lambda data: base64.b64encode(data).decode().rstrip('=').replace('+', '.')
digest = '$pbkdf2-sha512$310000$' + b64(salt) + '$' + b64(
    hashlib.pbkdf2_hmac('sha512', secret.encode(), salt, 310000))
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
crypt = ctypes.CDLL(ctypes.util.find_library('crypt')).crypt
crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
crypt.restype = ctypes.c_char_p
adguard_hash = crypt(b'synthetic', b'$2b$04$abcdefghijklmnopqrstuu').decode()
valid = {'adguard': {'username': 'fixture', 'password': 'synthetic', 'password_hash': adguard_hash},
         'sillytavern': {'username': 'fixture', 'password': 'synthetic'}, 'authelia': {
    'session_secret': secret, 'storage_encryption_key': '1' * 64,
    'oidc_hmac_secret': '2' * 64,
    'oidc_jwks_private_key': key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()).decode(),
    'admin': {'username': 'fixture', 'displayname': 'Fixture',
              'email': 'fixture@example.invalid',
              'password_hash': '$argon2id$v=19$m=65536,t=3,p=4$/u9R2s1hVrXeLt/XaXgjUw$zA3e0I5RS3gQIF5LfRuPuYLxj2n2EIPBrju3xeaJzOU',
              'oidc_subject': '11811811-8118-4118-8118-118118118118'},
    'oidc_clients': {name: {'secret': secret, 'secret_hash': digest}
                     for name in ('open_webui', 'proxmox', 'hermes')},
}}
cases = [('valid', valid, 0), ('old bundle', {'adguard': valid['adguard']}, 2)]
for name, path, value in (
    ('missing storage key', ('authelia', 'storage_encryption_key'), None),
    ('AdGuard mismatch', ('adguard', 'password'), 'wrong-password'),
    ('AdGuard colon username', ('adguard', 'username'), 'bad:name'),
    ('SillyTavern colon username', ('sillytavern', 'username'), 'bad:name'),
    ('invalid RSA', ('authelia', 'oidc_jwks_private_key'), 'not a PEM key'),
    ('invalid subject', ('authelia', 'admin', 'oidc_subject'), 'not a UUID'),
    ('mismatched client', ('authelia', 'oidc_clients', 'hermes', 'secret'), '3' * 64),
):
    data = copy.deepcopy(valid)
    parent = data
    for part in path[:-1]:
        parent = parent[part]
    if value is None:
        parent.pop(path[-1])
    else:
        parent[path[-1]] = value
    cases.append((name, data, 2))

with tempfile.TemporaryDirectory(prefix='authelia-secrets-') as directory:
    play = Path(directory) / 'preflight.yml'
    rendered_users = Path(directory) / 'users.yml'
    for name, data, status in cases:
        rendered_users.unlink(missing_ok=True)
        play.write_text(yaml.safe_dump([{
            'name': 'Synthetic Authelia preflight', 'hosts': 'localhost',
            'gather_facts': False, 'vars': {'secrets_runtime': data},
            'tasks': [preflight, {
                'name': 'Render synthetic users with the production template',
                'ansible.builtin.template': {
                    'src': str(role.parent / 'templates/authelia-users.yml.j2'),
                    'dest': str(rendered_users), 'mode': '0600',
                }, 'no_log': True,
            }],
        }]))
        result = subprocess.run(
            ['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(play)],
            capture_output=True, text=True)
        assert result.returncode == status, (name, result.stdout, result.stderr)
        if not status:
            users = yaml.safe_load(rendered_users.read_text())
            assert users['users']['fixture']['groups'] == ['admins']
        if status:
            assert not rendered_users.exists(), 'preflight allowed a write after failure'
            assert 'Missing or invalid Authelia/OIDC/AdGuard runtime keys' in result.stdout
        print(f'Authelia secret preflight: {name}: ok')
