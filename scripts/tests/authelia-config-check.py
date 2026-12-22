"""Log in to the production Authelia configuration through every OIDC client.

Called by authelia-config-fixture.sh with synthetic secrets. An Authelia that
does not start turns every gated site into a 502, so this also checks that the
files the configuration reads are the files Ansible distributes.
"""

import base64
import hashlib
import http.client
import json
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[2]
PORT, FIXTURE = int(sys.argv[1]), Path(sys.argv[2])
ISSUER = 'https://auth.kojigenba-srv.com'
HOUR = 3600
# client_id: (redirect URIs, ID token lifetime, profile claims in the ID token)
CLIENTS = {
    'open-webui': (['https://openwebui.kojigenba-srv.com/oauth/oidc/callback'], HOUR, False),
    'proxmox': (['https://192.168.10.11:8006', 'https://pve1.kojigenba-srv.com:8006'], HOUR, False),
    'hermes': (['https://hermes.kojigenba-srv.com/auth/callback'], 30 * 24 * HOUR, True),
}
PROFILE = {'preferred_username': 'fixture', 'name': 'Fixture', 'email': 'fixture@example.invalid'}
VERIFIER = 'v' * 43


def request(path, body=None, headers=None):
    connection = http.client.HTTPConnection('127.0.0.1', PORT, timeout=10)
    sent = {'Host': 'auth.kojigenba-srv.com', 'X-Forwarded-Proto': 'https',
            'Accept': 'text/html', **(headers or {})}
    if isinstance(body, dict):
        body = json.dumps(body)
        sent['Content-Type'] = 'application/json'
    connection.request('GET' if body is None else 'POST', path, body, sent)
    response = connection.getresponse()
    data = response.read()
    connection.close()
    return response, data


def fetch(path, body=None, headers=None):
    response, data = request(path, body, headers)
    assert response.status == 200, (path, response.status, data)
    return json.loads(data)


def login(username):
    response, data = request('/api/firstfactor', {
        'username': username, 'password': 'fixture-password', 'keepMeLoggedIn': False})
    assert response.status == 200 and json.loads(data)['status'] == 'OK', data
    return {'Cookie': response.getheader('Set-Cookie').split(';', 1)[0]}


def authorize(session, client, redirect, pkce=True):
    """Return the callback parameters, accepting consent when it is requested."""
    query = {'response_type': 'code', 'client_id': client, 'redirect_uri': redirect,
             'scope': 'openid profile email', 'state': 's' * 32, 'nonce': 'n' * 32}
    if pkce:
        challenge = hashlib.sha256(VERIFIER.encode()).digest()
        query |= {'code_challenge_method': 'S256',
                  'code_challenge': base64.urlsafe_b64encode(challenge).decode().rstrip('=')}
    location = f'{ISSUER}/api/oidc/authorization?{urlencode(query)}'
    consented = False
    for _ in range(4):
        response, data = request(location.removeprefix(ISSUER), headers=session)
        location = response.getheader('Location')
        assert location, (client, response.status, data)
        target = urlsplit(location)
        parameters = {key: value[0] for key, value in parse_qs(target.query).items()}
        if not location.startswith(ISSUER + '/'):
            assert location.split('?', 1)[0] == redirect, location
            return parameters, consented
        # Any other portal page, such as the second factor, is a failure.
        assert target.path == '/consent/openid/decision', (client, location)
        answer = fetch('/api/oidc/consent', {
            'flow_id': parameters['flow_id'], 'client_id': client,
            'consent': True, 'pre_configure': True}, session)
        location, consented = answer['data']['redirect_uri'], True
    raise AssertionError(f'{client}: authorization did not finish')


def check_files():
    """The configuration must use exactly the files that Ansible writes."""
    compose = ROOT / 'files/services/compose/authelia'
    referenced = set(re.findall(r'/run/secrets/authelia/([\w.-]+)', '\n'.join(
        (compose / name).read_text() for name in ('compose.yaml', 'config/configuration.yml'))))
    tasks = (ROOT / 'files/infrastructure/ansible/apps/roles/secrets/tasks/main.yml').read_text()
    loop = tasks.split('/etc/homelab/secrets/authelia/{{ item.name }}', 1)[1].split('register:', 1)[0]
    distributed = set(re.findall(r'^    - \{name: ([\w.-]+),', loop, re.M))
    distributed |= set(re.findall(r'dest: /etc/homelab/secrets/authelia/([\w.-]+)', tasks))
    # Authelia also starts without an HMAC secret, so an unused file is an error.
    # Only the runbook's identifier command reads oidc-subject.
    assert referenced == distributed - {'oidc-subject'}, referenced ^ distributed
    assert {path.name for path in FIXTURE.iterdir()} == distributed, distributed
    print('Authelia secret files match the ones Ansible distributes: ok')


def check_metadata():
    discovery = fetch('/.well-known/openid-configuration')
    assert discovery['issuer'] == ISSUER, discovery
    for name, path in (('jwks_uri', '/jwks.json'), ('token_endpoint', '/api/oidc/token'),
                       ('userinfo_endpoint', '/api/oidc/userinfo')):
        assert discovery[name] == ISSUER + path, discovery  # Allowed by the Caddyfile.
    keys = fetch('/jwks.json')['keys']
    assert [(key['kty'], key['alg'], key['use']) for key in keys] == [('RSA', 'RS256', 'sig')], keys
    source = (ROOT / 'files/services/compose/authelia/config/configuration.yml').read_text()
    assert sorted(re.findall(r'client_id: (\S+)', source)) == sorted(CLIENTS)
    print('OIDC issuer, endpoints, signing key and client inventory: ok')
    return keys[0]['kid']


def check_client(session, outsider, client, kid):
    redirects, lifetime, profile = CLIENTS[client]
    credentials = base64.b64encode(f'{client}:fixture-{client}'.encode()).decode()
    for index, redirect in enumerate(redirects):
        callback, consented = authorize(session, client, redirect)
        assert 'code' in callback, (client, callback)
        assert consented == (index == 0), f'{client}: consent was not remembered'
        tokens = fetch('/api/oidc/token', urlencode({
            'grant_type': 'authorization_code', 'code': callback['code'],
            'redirect_uri': redirect, 'code_verifier': VERIFIER}), {
                'Authorization': 'Basic ' + credentials,
                'Content-Type': 'application/x-www-form-urlencoded'})
        assert 'refresh_token' not in tokens and abs(tokens['expires_in'] - HOUR) < 5, client
        header, payload = (json.loads(base64.urlsafe_b64decode(part + '=='))
                           for part in tokens['id_token'].split('.')[:2])
        assert (header['alg'], header['kid']) == ('RS256', kid), header
        assert payload['iss'] == ISSUER and payload['aud'] == [client], payload
        assert payload['exp'] - payload['iat'] == lifetime, payload
        assert {key: payload[key] for key in PROFILE if key in payload} == (
            PROFILE if profile else {}), payload
        user = fetch('/api/oidc/userinfo', headers={'Authorization': 'Bearer ' + tokens['access_token']})
        assert all(user[key] == value for key, value in PROFILE.items()), user
    assert not authorize(session, client, redirects[0])[1], f'{client}: consent was not remembered'
    assert authorize(session, client, redirects[0], pkce=False)[0].get('error') == 'invalid_request', client
    assert authorize(outsider, client, redirects[0])[0].get('error') == 'access_denied', client
    print(f'{client}: one-factor login, consent, tokens, PKCE and admins-only: ok')


check_files()
key_id = check_metadata()
admin, guest = login('fixture'), login('outsider')
methods = fetch('/api/configuration', headers=admin)['data']['available_methods']
assert 'webauthn' in methods and 'totp' not in methods, methods
print('Authelia password login and WebAuthn enrollment methods: ok')
for name in CLIENTS:
    check_client(admin, guest, name, key_id)
