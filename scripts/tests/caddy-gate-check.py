"""Exercise the production sites with real Caddy, Authelia and Dagu; no secrets.

Only the global TLS/ACME settings and two LAN upstream addresses are replaced.
All Docker resources are unique homelab-gate-* names; only loopback is published.
Python's standard library and Docker are the only host dependencies.
"""

import base64
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / 'files/services/compose'
# Every site and the application addresses it may proxy to.
GATED = {
    'homepage': 'homepage:3000',
    'status': 'gatus:8080',
    'searxng': 'searxng:8080',
    'elastiflow': '192.168.10.103:5601',
    'sparkdash': 'sparkdash:5555',
    'dns': 'adguard:3000',
    'hf-downloader': 'hf-downloader:8080',
    'sillytavern': 'sillytavern:8000',
    'prod': 'stashpad-prod:8080',
    'staging': 'stashpad-staging:8080',
    'prod.stashpad': 'stashpad-prod:8080',
    'staging.stashpad': 'stashpad-staging:8080',
}
UNGATED = {
    'auth': 'authelia:9091',
    'openwebui': 'open-webui:8080',
    'hermes': '192.168.10.104:9120',
    'mcp-searxng': 'mcp-searxng:3000',
}
IDENTITY = {'Remote-User': 'fixture', 'Remote-Groups': 'admins',
            'Remote-Email': 'fixture@example.invalid', 'Remote-Name': 'Fixture'}
PREFIX = f'homelab-gate-{os.getpid()}-{secrets.token_hex(3)}'
TLS = ssl._create_unverified_context()  # Local, ephemeral CA only.


class LocalHTTPS(http.client.HTTPSConnection):
    def __init__(self, site, port, timeout=5):
        super().__init__(f'{site}.kojigenba-srv.com', port, context=TLS, timeout=timeout)

    def connect(self):
        self.sock = TLS.wrap_socket(socket.create_connection(('127.0.0.1', self.port), self.timeout),
                                    server_hostname=self.host)


def docker(*args):
    return subprocess.check_output(['docker', *map(str, args)], text=True).strip()


def image(project):
    return re.search(r'^    image: (\S+)',
                     (COMPOSE / project / 'compose.yaml').read_text(), re.M)[1]


def eventually(check, seconds=25):
    deadline = time.monotonic() + seconds
    while True:
        try:
            return check()
        except (AssertionError, OSError, http.client.HTTPException):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.2)


def require(value):
    assert value


def proxies(routes, gated=False, trusted=False):
    """Walk adapted routes in order; return (app proxies, gated afterwards).

    Each app proxy is (dial, gated, trusted): whether an unconditional
    forward_auth ran before it and whether remote_ip encloses it. A gate inside
    a route with a matcher does not count for the routes after it.
    """
    found = []
    for route in routes:
        match = route.get('match', [])
        inside = gated
        limited = trusted or bool(match) and all('remote_ip' in m for m in match)
        for handler in route.get('handle', []):
            kind = handler['handler']
            if kind == 'subroute':
                nested, inside = proxies(handler['routes'], inside, limited)
                found += nested
            elif kind == 'reverse_proxy':
                dials = [upstream['dial'] for upstream in handler['upstreams']]
                if handler.get('rewrite', {}).get('uri') == '/api/authz/forward-auth':
                    assert dials == ['authelia:9091'], dials
                    inside = True
                else:
                    found += [(dial, inside, limited) for dial in dials]
            else:
                # An unknown handler may serve content; review it, then add it.
                assert kind in ('headers', 'static_response'), kind
        if not match:
            gated = inside
    return found, gated


def check_inventory(source, adapted):
    # Inspect the adapted routing tree of the production Caddyfile: a new site,
    # a wrong upstream or a path served before the gate cannot silently pass.
    actual = {}
    for server in adapted['apps']['http']['servers'].values():
        assert 'errors' not in server
        for route in server['routes']:
            hosts = [host for match in route['match'] for host in match['host']]
            assert len(hosts) == 1 and hosts[0] not in actual, hosts
            actual[hosts[0]] = set(proxies(route['handle'][0]['routes'])[0])
            assert len(route['handle']) == 1, hosts
    assert set(actual) == {f'{site}.kojigenba-srv.com' for site in {**GATED, **UNGATED}}, set(actual)
    for site, dial in GATED.items():
        assert actual[f'{site}.kojigenba-srv.com'] == {(dial, True, True)}, (site, actual)
    for site, dial in UNGATED.items():
        found = actual[f'{site}.kojigenba-srv.com']
        assert {(d, gated) for d, gated, _ in found} == {(dial, False)}, (site, found)
    assert 'basic_auth' not in source
    # The decision to omit the Agent /search bypass depends on these settings.
    agent = ROOT / 'files/infrastructure/ansible/agent/roles/agent_stack/templates/config.yaml.j2'
    config = agent.read_text()
    disabled = config.split('disabled_toolsets:', 1)[1].split('max_turns:', 1)[0]
    assert re.search(r'^    - web$', disabled, re.M)
    assert 'agent_stack_mcp_searxng_url' in config and 'searxng_web_search' in config
    assert 'remote_ip 192.168.10.104' not in source
    print('Exact site/upstream/gate inventory and disabled Agent web toolset: ok', flush=True)


def main():
    start = time.monotonic()
    containers, volumes, network_created = [], [], False
    network = PREFIX + '-net'
    with tempfile.TemporaryDirectory(prefix='homelab-gate-') as directory:
        work = Path(directory)
        work.chmod(0o755)

        def run(name, img, args=(), command=(), net=True):
            full = PREFIX + '-' + name
            # Track before creating, so failures during startup are cleaned too.
            containers.append(full)
            return docker('run', '-d', '--name', full, '--memory', '1g',
                          '--network', network if net else 'none', *args, img, *command)

        def port(name, inside):
            return int(docker('port', PREFIX + '-' + name, f'{inside}/tcp').rsplit(':', 1)[1])

        def request(site, path='/__echo', method='GET', headers=None, body=None):
            conn = LocalHTTPS(site, caddy_port)
            h = {'Host': f'{site}.kojigenba-srv.com', 'Accept': 'text/html', **(headers or {})}
            if isinstance(body, dict):
                body = json.dumps(body)
                h['Content-Type'] = 'application/json'
            conn.request(method, path, body=body, headers=h)
            response = conn.getresponse()
            data = response.read()
            result = (response.status, dict(response.getheaders()), data)
            conn.close()
            return result

        try:
            imgs = {p: image(p) for p in ('edge', 'authelia', 'hf-downloader')}
            def pull(img):
                if subprocess.run(['docker', 'image', 'inspect', img],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
                    docker('pull', img)
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(pull, imgs.values()))
            docker('network', 'create', network)
            network_created = True
            # Generate only synthetic credentials. No repository env/bundle is read.
            hashed = docker('run', '--rm', '--name', PREFIX + '-hash', '--network', 'none',
                            imgs['authelia'], 'authelia', 'crypto', 'hash', 'generate',
                            'argon2', '--password', 'fixture-password')
            hashed = re.search(r'Digest: (\S+)', hashed)[1]
            (work / 'users.yml').write_text(
                f'users:\n  fixture:\n    displayname: Fixture\n    password: {hashed}\n'
                '    email: fixture@example.invalid\n    groups: [admins]\n')
            for file, value in [('session-secret', '0' * 64), ('storage-encryption-key', '1' * 64)]:
                (work / file).write_text(value)
            run('authelia', imgs['authelia'], [
                '--network-alias', 'authelia', '--user', '10003:10003', '--read-only',
                '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true',
                '--tmpfs', '/tmp:uid=10003,gid=10003,mode=1777',
                '--tmpfs', '/data:uid=10003,gid=10003,mode=0700',
                '-v', f'{COMPOSE}/authelia/config:/config:ro',
                '-v', f'{work}:/run/secrets/authelia:ro',
                '-e', 'AUTHELIA_SESSION_SECRET_FILE=/run/secrets/authelia/session-secret',
                '-e', 'AUTHELIA_STORAGE_ENCRYPTION_KEY_FILE=/run/secrets/authelia/storage-encryption-key',
            ], ['authelia', '--config', '/config/configuration.yml', '--config.experimental.filters', 'template'])

            volume = PREFIX + '-dagu-state'
            docker('volume', 'create', volume)
            volumes.append(volume)
            dagu = (COMPOSE / 'hf-downloader/config.yaml').read_text()
            assert 'mode: none' in dagu
            (work / 'dagu.yaml').write_text(dagu.replace('mode: none', 'mode: builtin'))
            (work / 'dags').mkdir()
            # No network downloads or production storage: only a safe sleep/echo DAG.
            (work / 'dags/hf-download.yaml').write_text(
                'name: hf-download\nqueue: hf-download\nsteps:\n  - name: fixture\n'
                '    command: sh -c "echo fixture-start; sleep 2; echo fixture-end"\n')
            run('dagu', imgs['hf-downloader'], [
                '--network-alias', 'real-dagu', '--user', '10002:10002', '--read-only',
                '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true',
                '--tmpfs', '/tmp:uid=10002,gid=10002,mode=1777',
                '-v', f'{volume}:/var/lib/dagu',
                '-v', f'{work}/dagu.yaml:/var/lib/dagu/config.yaml:ro',
                '-v', f'{work}/dags:/etc/dagu/dags:ro',
                '-v', f'{COMPOSE}/hf-downloader/base.yaml:/etc/dagu/base.yaml:ro',
                '-e', 'DAGU_HOME=/var/lib/dagu', '-p', '127.0.0.1::8080',
            ])
            dagu_port = port('dagu', 8080)

            def direct(path, method='GET', body=None):
                conn = http.client.HTTPConnection('127.0.0.1', dagu_port, timeout=5)
                data = json.dumps(body) if body is not None else None
                conn.request(method, path, data, {'Content-Type': 'application/json'})
                response = conn.getresponse()
                result = response.status, response.read()
                conn.close()
                return result

            eventually(lambda: require(direct('/api/v1/health')[0] == 200))
            status, body = direct('/api/v1/auth/setup', 'POST',
                                  {'username': 'fixture', 'password': 'Fixture-password-118!'})
            assert status == 200, (status, body)
            assert direct('/api/v1/dags')[0] == 401
            # A real named volume with a builtin administrator survives this switch.
            docker('stop', '-t', '1', PREFIX + '-dagu')
            (work / 'dagu.yaml').write_text(dagu)
            docker('start', PREFIX + '-dagu')
            dagu_port = port('dagu', 8080)
            eventually(lambda: require(direct('/api/v1/dags')[0] == 200))
            print('Real Dagu: builtin administrator -> none, same named volume: ok', flush=True)

            aliases = ['adguard', 'stashpad-prod', 'stashpad-staging', 'gatus', 'homepage',
                       'sillytavern', 'open-webui', 'searxng', 'mcp-searxng', 'sparkdash',
                       'hf-downloader', 'lan-fixture']
            run('upstream', imgs['hf-downloader'], [
                *(arg for alias in aliases for arg in ('--network-alias', alias)),
                '-v', f'{ROOT}/scripts/tests/caddy-gate-upstream.py:/fixture.py:ro',
                '--entrypoint', '/opt/hf/bin/python', '-p', '127.0.0.1::8080',
            ], ['/fixture.py'])
            echo_port = port('upstream', 8080)

            def hits():
                conn = http.client.HTTPConnection('127.0.0.1', echo_port, timeout=5)
                conn.request('GET', '/__hits')
                result = json.loads(conn.getresponse().read())
                conn.close()
                return result

            source = (COMPOSE / 'edge/Caddyfile').read_text()
            local = re.sub(r'^\{\n.*?^\}', '{\n\tadmin localhost:2019\n\tauto_https disable_redirects\n'
                           '\tskip_install_trust\n\tlocal_certs\n}', source, count=1, flags=re.M | re.S)
            for address in ('192.168.10.103:5601', '192.168.10.104:9120'):
                local = local.replace(address, 'lan-fixture:' + address.rsplit(':', 1)[1])
            (work / 'Caddyfile').write_text(local)
            basic = {'ADGUARD_BASIC_AUTH': base64.b64encode(b'adguard:fixture').decode(),
                     'SILLYTAVERN_BASIC_AUTH': base64.b64encode(b'silly:fixture').decode()}
            # Caddy trusts its bridge gateway for host/loopback tests. A second
            # bridge peer remains untrusted; forged XFF must not change that.
            gateway = json.loads(docker('network', 'inspect', network))[0]['IPAM']['Config'][0]['Gateway']
            env = ['-e', f'CADDY_TRUSTED_NETWORKS={gateway}/32',
                   '-e', 'ACME_EMAIL=fixture@example.invalid',
                   '-e', 'CF_API_TOKEN=' + 'a' * 40,
                   # Removed Basic variables remain harmless even if malformed.
                   '-e', 'GATUS_BASIC_AUTH_USER=unused', '-e', 'GATUS_BASIC_AUTH_HASH=unused']
            mount = ['-v', f'{work}/Caddyfile:/etc/caddy/Caddyfile:ro']
            # Validate the production config, including DNS plugin, with empty
            # Basic envs before starting the local TLS version.
            docker('run', '--rm', '--name', PREFIX + '-validate', '--network', 'none',
                   '-v', f'{COMPOSE}/edge/Caddyfile:/etc/caddy/Caddyfile:ro', *env,
                   imgs['edge'], 'caddy', 'validate', '--config', '/etc/caddy/Caddyfile')
            adapted = json.loads(docker('run', '--rm', '--name', PREFIX + '-adapt', '--network', 'none',
                                        '-v', f'{COMPOSE}/edge/Caddyfile:/etc/caddy/Caddyfile:ro', *env,
                                        imgs['edge'], 'caddy', 'adapt', '--config', '/etc/caddy/Caddyfile'))
            check_inventory(source, adapted)
            run('caddy', imgs['edge'], [*mount, *env, '-p', '127.0.0.1::443',
                                      '--tmpfs', '/data', '--tmpfs', '/config',
                                      '--network-alias', 'fixture-caddy'])
            caddy_port = port('caddy', 443)
            eventually(lambda: require(request('auth', '/api/health')[0] == 200))
            eventually(lambda: require(len(hits()) >= 0))

            def login():
                status, headers, body = request('auth', '/api/firstfactor', 'POST', body={
                    'username': 'fixture', 'password': 'fixture-password',
                    'keepMeLoggedIn': False, 'targetURL': 'https://homepage.kojigenba-srv.com/'})
                assert status == 200, (status, body)
                cookie = headers['Set-Cookie'].split(';', 1)[0]
                assert cookie.startswith('authelia_session=')
                return cookie

            cookie = login()
            fake = {k: 'mallory' for k in IDENTITY}
            for site in sorted(GATED):
                before = len(hits())
                for method in ('GET', 'POST'):
                    status, headers, body = request(site, method=method, headers=fake)
                    assert status == (302 if method == 'GET' else 303), (site, status, body)
                    assert headers['Location'].startswith('https://auth.kojigenba-srv.com/')
                status, _, _ = request(site, headers={
                    'Cookie': 'app=one',
                    'Authorization': 'Basic ' + base64.b64encode(b'fixture:fixture-password').decode()})
                assert status == 302, (site, status)
                for path in ('/', '/api/x', '/ws', '/assets/x.js', '/manifest.webmanifest'):
                    assert request(site, path)[0] == 302, (site, path)
                assert len(hits()) == before, site
                for cookies, expected in [(cookie, None), (cookie + '; app=one', 'app=one'),
                                          ('a=1; ' + cookie + '; b=2', 'a=1; b=2'),
                                          ('app=one; ' + cookie, 'app=one'),
                                          (cookie + '; authelia_session_extra=x; xauthelia_session=y',
                                           'authelia_session_extra=x; xauthelia_session=y')]:
                    status, _, data = request(site, headers={**fake, 'Cookie': cookies,
                                                            'Authorization': 'Bearer client'})
                    assert status == 200, (site, status, data)
                    upstream = json.loads(data)['headers']
                    assert all(upstream.get(k) == v for k, v in IDENTITY.items()), upstream
                    # AdGuard prefers even a stale session cookie to Basic.
                    assert upstream.get('Cookie') == (None if site == 'dns' else expected), upstream
                    # Empty env startup is valid; reload below supplies the real
                    # synthetic values for the overwrite checks.
                    assert upstream.get('Authorization') == ('Basic' if site in ('dns', 'sillytavern')
                                                             else 'Bearer client'), upstream
            print('All 12 gates: anonymous blocked, identity/cookie cleanup, empty Basic env startup: ok', flush=True)

            # Set env-placeholder values in the local fixture file, then reload
            # the same Caddy process (no second stack startup).
            populated = local
            for var, value in basic.items():
                populated = populated.replace('{$' + var + '}', value)
            (work / 'Caddyfile').write_text(populated)
            docker('exec', PREFIX + '-caddy', 'caddy', 'reload', '--address', 'localhost:2019',
                   '--config', '/etc/caddy/Caddyfile')

            for site, var in [('dns', 'ADGUARD_BASIC_AUTH'), ('sillytavern', 'SILLYTAVERN_BASIC_AUTH')]:
                for authorization in ('Basic forged', 'Bearer forged', None):
                    headers = {'Cookie': cookie}
                    if authorization:
                        headers['Authorization'] = authorization
                    status, _, data = request(site, headers=headers)
                    assert status == 200
                    assert json.loads(data)['headers']['Authorization'] == 'Basic ' + basic[var]
            print('AdGuard/SillyTavern Basic injection and client Authorization overwrite: ok', flush=True)

            for site in sorted(UNGATED.keys() - {'auth'}):
                for cookies, expected in [(cookie, None), ('a=1; ' + cookie + '; b=2', 'a=1; b=2'),
                                          ('app=one', 'app=one'), ('', None)]:
                    status, _, data = request(site, headers={**fake, 'Cookie': cookies})
                    assert status == 200, (site, status, data)
                    upstream = json.loads(data)['headers']
                    assert upstream.get('Cookie') == expected
                    assert all(k not in upstream for k in IDENTITY), upstream
                assert request(site)[0] == 200
            status, _, body = request('auth', '/api/state', headers={'Cookie': cookie})
            assert status == 200 and json.loads(body)['data']['username'] == 'fixture', body
            assert request('hermes', '/api/host-terminal/ws')[0] == 403
            print('Ungated apps, auth session preservation, Hermes terminal denial: ok', flush=True)

            # A real untrusted TCP peer. No forwarded-header trust shortcut.
            probe = '''import http.client, ssl
for site in %r:
 c=http.client.HTTPSConnection(site+'.kojigenba-srv.com',443,context=ssl._create_unverified_context())
 import socket
 c.sock=ssl._create_unverified_context().wrap_socket(socket.create_connection(('fixture-caddy',443)),server_hostname=c.host)
 c.request('GET','/__echo',headers={'Host':site+'.kojigenba-srv.com','X-Forwarded-For':%r})
 r=c.getresponse(); assert r.status==403,(site,r.status); r.read(); c.close()
''' % (sorted([*GATED, 'hermes', 'mcp-searxng']), gateway)
            docker('exec', PREFIX + '-upstream', '/opt/hf/bin/python', '-c', probe)
            print('All restricted sites: untrusted peer + forged XFF denied: ok', flush=True)

            def stream(site, path):
                conn = LocalHTTPS(site, caddy_port, timeout=3)
                conn.request('GET', path, headers={'Host': f'{site}.kojigenba-srv.com', 'Cookie': cookie})
                response = conn.getresponse()
                assert response.status == 200
                started = time.monotonic()
                first = response.readline()
                assert first == b'data: first\n' and time.monotonic() - started < 0.5, first
                response.readline()
                started = time.monotonic()
                assert response.readline() == b'data: second\n'
                assert 0.3 < time.monotonic() - started < 1.3
                conn.close()

            def websocket(site):
                sock = TLS.wrap_socket(socket.create_connection(('127.0.0.1', caddy_port), timeout=3),
                                       server_hostname=f'{site}.kojigenba-srv.com')
                sock.sendall((f'GET /__ws HTTP/1.1\r\nHost: {site}.kojigenba-srv.com\r\n'
                              f'Cookie: {cookie}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                              'Sec-WebSocket-Version: 13\r\n'
                              'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n').encode())
                data = b''
                while not data.endswith(b'\r\n\r\n'):
                    data += sock.recv(1)
                assert b'101 Switching Protocols' in data, data
                sock.sendall(b'\x81\x85abcd' + bytes(c ^ b'abcd'[i % 4] for i, c in enumerate(b'hello')))
                reader = sock.makefile('rb')
                assert reader.read(7) == b'\x81\x05hello'
                reader.close()
                sock.close()

            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = [pool.submit(stream, site, '/__stream') for site in ('sparkdash', 'hf-downloader')]
                futures += [pool.submit(websocket, site) for site in ('elastiflow', 'sparkdash')]
                for future in futures:
                    future.result()
            print('Gated SSE immediate delivery + spaced events, WebSocket handshake/text echo: ok', flush=True)

            # Real-image UI API surface: all reads pass; mutations remain narrow.
            for path in ('/', '/dags', '/queues', '/dag-runs', '/api/v1/health', '/api/v1/dags',
                         '/api/v1/dags/hf-download', '/api/v1/queues', '/api/v1/dag-runs',
                         '/api/v1/dag-run-activity', '/api/v1/dags/labels', '/api/v1/license/status',
                         '/api/v1/profiles', '/api/v1/remote-nodes', '/api/v1/services/scheduler/pause',
                         '/api/v1/views', '/api/v1/workspaces', '/api/v1/workspaces/deprecation'):
                status, _, body = request('hf-downloader', path, headers={'Cookie': cookie})
                assert status == 200, (path, status, body)
            for method, path in [('POST', '/api/v1/auth/' + action) for action in ('setup', 'login', 'change-password')] + [
                ('POST', '/api/v1/dags/hf-download/start'), ('POST', '/api/v1/dags/hf-download/start-sync'),
                ('POST', '/api/v1/dag-runs'), ('POST', '/api/v1/dag-runs/enqueue'),
                ('POST', '/api/v1/dag-runs/hf-download/run/edit-retry'),
                ('PUT', '/api/v1/dags/hf-download/spec'), ('DELETE', '/api/v1/dags/hf-download'),
                ('GET', '/mcp'), ('GET', '/api/v1/terminal/ws'), ('GET', '/api/v2/dags')]:
                before = len(hits())
                status, _, _ = request('hf-downloader', path, method, {'Cookie': cookie}, {})
                assert status == 403, (method, path, status)
                assert len(hits()) == before, path
            for path in ('/api/v1/events/stream/topics', '/api/v1/dags/hf-download/enqueue',
                         '/api/v1/dags/hf-download/stop-all', '/api/v1/dag-runs/hf-download/run/retry',
                         '/api/v1/dag-runs/hf-download/run/stop'):
                before = len(hits())
                request('hf-downloader', path, 'POST', {'Cookie': cookie}, {})
                assert len(hits()) == before + 1, path
            # Successful safe work, rather than just proving a route reached a
            # backend error. Never execute the production download DAG.
            status, _, body = request('hf-downloader', '/api/v1/dags/hf-download/enqueue',
                                      'POST', {'Cookie': cookie}, {'dagRunId': 'fixture-safe'})
            assert status == 200, (status, body)
            for path in ('/api/v1/dag-runs/hf-download/fixture-safe',
                         '/api/v1/dag-runs/hf-download/fixture-safe/log'):
                eventually(lambda: require(request('hf-downloader', path,
                                                    headers={'Cookie': cookie})[0] == 200))
            print('Real Dagu UI read APIs + preserved mutation/path allow-list: ok', flush=True)

            if os.environ.get('CADDY_GATE_BROWSER_MODULE'):
                # Optional local full-browser acceptance using an installed
                # Playwright module; CI uses the API regression above.
                subprocess.run(['node', str(ROOT / 'scripts/tests/caddy-gate-browser.cjs'),
                                str(caddy_port), cookie], check=True)

            docker('stop', '-t', '1', PREFIX + '-authelia')
            before = len(hits())

            def fail_closed(site):
                for headers in ({}, {'Cookie': cookie}):
                    assert request(site, headers=headers)[0] == 502, site

            # Stopped containers disappear from Docker DNS; its negative lookup
            # delay is independent for every site. Check them concurrently.
            with ThreadPoolExecutor(max_workers=12) as pool:
                list(pool.map(fail_closed, sorted(GATED)))
            assert len(hits()) == before
            assert request('openwebui')[0] == 200
            print('Authelia stopped: all gates fail closed, ungated app remains reachable: ok', flush=True)
            print(f'caddy-gate-check: passed in {time.monotonic() - start:.1f}s', flush=True)
        except BaseException:
            for container in containers:
                subprocess.run(['docker', 'logs', '--tail', '25', container], check=False)
            raise
        finally:
            for container in reversed(containers):
                subprocess.run(['docker', 'rm', '-fv', container], stdout=subprocess.DEVNULL, check=False)
            for volume in volumes:
                docker('volume', 'rm', volume)
            if network_created:
                docker('network', 'rm', network)


if __name__ == '__main__':
    main()
