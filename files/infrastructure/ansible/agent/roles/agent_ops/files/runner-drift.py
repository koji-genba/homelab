#!/usr/bin/python3
"""Root-only Agent-side comparison and notification; no Runner secrets."""
import fcntl
import fnmatch
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request


def validate(snapshot):
    if (not isinstance(snapshot, dict) or snapshot.get('version') != 1
            or not isinstance(snapshot.get('items'), list)
            or any(not isinstance(s, str) or len(s) > 16384 for s in snapshot['items'])
            or len(snapshot['items']) > 100000):
        raise ValueError('invalid snapshot')
    return snapshot


def filtered(snapshot, excludes):
    return {s for s in validate(snapshot)['items']
            if not any(fnmatch.fnmatchcase(s, pattern) for pattern in excludes)}


def changes(previous, current, excludes):
    if previous is None:
        return []
    old, new = filtered(previous, excludes), filtered(current, excludes)
    added, removed = sorted(new - old), sorted(old - new)
    if not added and not removed:
        return []
    # Bound Discord messages and keep untrusted names inside one code fence.
    lines = [f'Runner: IaC の外で変化がありました（追加 {len(added)} / 消滅 {len(removed)}）', '```']
    for mark, entries in (('+', added), ('-', removed)):
        for entry in entries[:3]:
            display = ''.join('?' if ord(c) < 32 or 127 <= ord(c) <= 159
                              or c in '\u2028\u2029' else "'" if c == '`' else c
                              for c in entry.replace('\t', '  '))
            if len(display) > 218:
                # Fingerprints end the inventory row; retain them even for long names.
                _, separator, digest = display.rpartition('  sha256=')
                suffix = (separator + digest if separator and len(digest) == 64
                          and all(c in '0123456789abcdef' for c in digest) else '')
                display = display[:217 - len(suffix)] + '…' + suffix
            lines.append(mark + ' ' + display)
        if len(entries) > 3:
            lines.append(f'{mark} … ほか {len(entries) - 3} 件（Agent の snapshot を確認）')
    lines.append('```')
    return ['\n'.join(lines)]


def transition(state, snapshot, now, renotify, excludes):
    """Failure leaves the last good baseline intact; notification retry is transactional."""
    result = dict(state)
    messages = []
    if snapshot is None:
        if not state.get('failed') or now - state.get('notified', 0) >= renotify:
            messages.append('Runner の IaC 外チェックに失敗しました（SSH・収集・形式のエラー。Agent の journal を確認）')
            result['notified'] = now
        result['failed'] = True
    else:
        validate(snapshot)
        if state.get('failed'):
            messages.append('Runner の IaC 外チェックが復旧しました')
        messages.extend(changes(state.get('snapshot'), snapshot, excludes))
        result.update(snapshot=snapshot, failed=False)
    return result, messages


def notify(message):
    url = os.environ.get('OPERATOR_WEBHOOK_URL', '')
    if not url:
        raise RuntimeError('operator webhook is not configured')
    request = urllib.request.Request(url, data=json.dumps(
        {'content': message, 'allowed_mentions': {'parse': []}}).encode(),
        headers={'Content-Type': 'application/json', 'User-Agent': 'homelab-runner-drift'}, method='POST')
    with urllib.request.urlopen(request, timeout=15) as response:
        response.read(1024)


def run(config):
    state_dir = Path(config['state_dir'])
    path = state_dir / 'runner-drift.json'
    with (state_dir / 'runner-drift.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = json.loads(path.read_text()) if path.exists() else {}
        try:
            raw = subprocess.check_output([
                '/usr/bin/ssh', '-F', '/dev/null', '-T', '-o', 'BatchMode=yes',
                '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=yes',
                '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=15',
                '-o', 'ServerAliveCountMax=2', '-o', 'UpdateHostKeys=no',
                '-o', 'UserKnownHostsFile=' + config['known_hosts'],
                '-i', config['key'], config['user'] + '@' + config['host']],
                timeout=180, stderr=subprocess.DEVNULL)
            if len(raw) > 8 * 1024 * 1024:
                raise ValueError('snapshot too large')
            snapshot = validate(json.loads(raw))
        except (OSError, ValueError, subprocess.SubprocessError):
            snapshot = None
        updated, messages = transition(state, snapshot, int(time.time()),
                                       config['renotify'], config['excludes'])
        for message in messages:
            notify(message)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(updated, ensure_ascii=True) + '\n')
        tmp.replace(path)
        if snapshot is None:
            print('runner-drift collection failed; last good snapshot retained', file=sys.stderr)
        return 1 if snapshot is None else 0


def main():
    os.umask(0o077)
    if os.getuid() != 0:
        return 1
    try:
        return run(json.loads(Path('/etc/homelab-runner-drift.json').read_text()))
    except Exception:
        # Never log webhook URLs, SSH stderr, file bodies or exception text.
        print('runner-drift failed; state retained, check root configuration/delivery', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
