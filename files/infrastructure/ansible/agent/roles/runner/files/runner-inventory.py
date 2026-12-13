#!/usr/bin/python3
"""Read-only inventory, invoked with python3 -I as the execution user.

Never run user-installed tools, shell startup files or Git hooks. Only names,
versions, file hashes and Git status paths leave the Runner; no file bodies.
"""
import glob
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys


def command(argv, home):
    return subprocess.check_output(argv, timeout=30, stderr=subprocess.DEVNULL,
                                   env={'PATH': '/usr/bin:/bin', 'HOME': str(home),
                                        'LC_ALL': 'C', 'GIT_OPTIONAL_LOCKS': '0',
                                        'GIT_CONFIG_NOSYSTEM': '1',
                                        'GIT_CONFIG_GLOBAL': '/dev/null'})


def fingerprint(path):
    if path.is_symlink():
        return 'link=' + os.readlink(path)
    return 'sha256=' + hashlib.sha256(path.read_bytes()).hexdigest()


def listeners(raw):
    result = set()
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) < 6 or fields[0] not in ('tcp', 'udp'):
            raise ValueError('invalid ss output')
        endpoint = fields[4]
        address = endpoint.rsplit(':', 1)[0].strip('[]').split('%')[0]
        try:
            ip = ipaddress.ip_address(address)
            if ip.is_loopback or (ip.version == 6 and ip.ipv4_mapped and ip.ipv4_mapped.is_loopback):
                continue
        except ValueError:
            if address != '*':
                raise
        result.add('listen\t' + fields[0] + '\t' + endpoint)
    return result


def packages(root):
    """Top-level packages, including scoped names; don't walk dependencies."""
    if not root.exists():
        return []
    result = list(root.glob('*/package.json'))
    result.extend(root.glob('@*/*/package.json'))
    return result


def collect(home, config):
    rows = listeners(command(['/usr/bin/ss', '-H', '-tlnu'], home).decode())
    for directory in ('.config/systemd/user', '.config/systemd/user.control',
                      '.local/share/systemd/user'):
        root = home / directory
        if root.exists():
            for parent, dirs, files in os.walk(root, followlinks=False):
                # Include directory symlinks, notably *.wants links, without following them.
                for name in files + [d for d in dirs if (Path(parent) / d).is_symlink()]:
                    path = Path(parent) / name
                    rows.add('unit\t' + str(path.relative_to(home)) + '\t' + fingerprint(path))
    for manifest in (home / '.npm/_npx').glob('*/package.json'):
        data = json.loads(manifest.read_text())
        for name, version in data.get('dependencies', {}).items():
            actual = manifest.parent / 'node_modules' / name / 'package.json'
            installed = json.loads(actual.read_text()).get('version', '?') if actual.exists() else '?'
            rows.add(f'npx\t{name}\t{version}\tinstalled={installed}')
    roots = {Path('/usr/lib/node_modules'), Path('/usr/local/lib/node_modules')}
    # Read only prefix from the user's npm config; never emit config bodies/auth fields.
    npmrc = home / '.npmrc'
    if npmrc.exists():
        for line in npmrc.read_text().splitlines():
            key, sep, value = line.partition('=')
            if sep and key.strip() == 'prefix':
                prefix = value.strip().replace('${HOME}', str(home))
                if prefix.startswith('~/'):
                    prefix = str(home / prefix[2:])
                if not Path(prefix).is_absolute():
                    raise ValueError('npm prefix must be absolute')
                roots.add(Path(prefix) / 'lib/node_modules')
    roots.update(Path(p) for p in config.get('npm_roots', []))
    for root in roots:
        for manifest in packages(root):
            data = json.loads(manifest.read_text())
            name = data.get('name', manifest.parent.name)
            if name not in ('npm', 'corepack'):
                rows.add(f'npm\t{root}\t{name}\t{data.get("version", "?")}')
    bindir = home / '.local/bin'
    if bindir.exists():
        for path in bindir.iterdir():
            if path.is_symlink() or path.is_file():
                rows.add('bin\t' + path.name + '\t' + fingerprint(path))
    tool_roots = {home / '.local/share/uv/tools', home / '.local/share/pipx/venvs',
                  home / '.local/pipx/venvs'}
    tool_roots.update(Path(p) for p in config.get('tool_roots', []))
    for root in tool_roots:
        if root.exists():
            for path in root.iterdir():
                if path.is_dir() and not path.name.startswith('.'):
                    rows.add('tool\t' + str(path))
                    for name in ('uv-receipt.toml', 'pipx_metadata.json'):
                        metadata = path / name
                        if metadata.exists():
                            rows.add('tool-metadata\t' + str(metadata) + '\t' + fingerprint(metadata))
    for pattern in config['checkout_globs']:
        for name in glob.glob(pattern):
            repo = Path(name)
            # agent-job linked worktrees have a .git FILE, primary checkouts a directory.
            if not (repo / '.git').is_dir():
                continue
            raw = command(['/usr/bin/git', '-c', 'core.fsmonitor=false', '-C', str(repo),
                           'status', '--porcelain=v1', '-z', '--untracked-files=all'], home)
            entries = iter(raw.decode('utf-8', 'surrogateescape').split('\0'))
            for entry in entries:
                if not entry:
                    continue
                rows.add('checkout\t' + str(repo) + '\t' + json.dumps(entry, ensure_ascii=True))
                if entry[0] in 'RC' or entry[1] in 'RC':
                    rows.add('checkout\t' + str(repo) + '\tfrom=' + json.dumps(next(entries)))
    return {'version': 1, 'items': sorted(rows)}


def main():
    config = json.loads(Path('/etc/homelab-runner-inventory.json').read_text())
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    try:
        snapshot = collect(home, config)
        encoded = json.dumps(snapshot, ensure_ascii=True)
        if len(snapshot['items']) > 100000 or len(encoded) > 8 * 1024 * 1024:
            raise ValueError('inventory too large')
        print(encoded)
    except (OSError, ValueError, subprocess.SubprocessError, StopIteration):
        # Never disclose file bodies or subprocess stderr (potential credentials).
        print('runner inventory collection failed', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
