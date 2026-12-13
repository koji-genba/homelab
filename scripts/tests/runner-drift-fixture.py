#!/usr/bin/env python3
"""Offline inventory/comparison fixtures: temporary files, no live SSH/secrets."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / 'files/infrastructure/ansible/agent/roles'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


collector = load('inventory', ROLES / 'runner/files/runner-inventory.py')
monitor = load('drift', ROLES / 'agent_ops/files/runner-drift.py')


def snap(*items):
    return {'version': 1, 'items': list(items)}


class Drift(unittest.TestCase):
    def test_baseline_change_exclusion_and_notice(self):
        first = snap('unit\tmf.service', 'listen\ttcp\t0.0.0.0:22')
        state, messages = monitor.transition({}, first, 10, 21600, [])
        self.assertEqual(messages, [])
        self.assertEqual(monitor.transition(state, first, 20, 21600, [])[1], [])
        second = snap('npx\tpkg\t1.2.3', 'listen\ttcp\t0.0.0.0:22')
        messages = monitor.transition(state, second, 30, 21600, [])[1]
        self.assertEqual(messages, ['Runner: IaC の外で変化がありました（追加 1 / 消滅 1）\n'
                                    '```\n+ npx  pkg  1.2.3\n- unit  mf.service\n```'])
        excludes = ['listen\ttcp\t0.0.0.0:22', 'listen\ttcp\t[[]::]:22']
        self.assertEqual(monitor.changes(snap(), snap(*excludes[:1], 'listen\ttcp\t[::]:22'), excludes), [])
        self.assertTrue(monitor.changes(snap(), snap('listen\ttcp\t0.0.0.0:8766'), excludes))
        self.assertEqual(monitor.changes(first, second, ['unit\t*', 'npx\t*']), [])

    def test_failure_recovery_and_bad_input(self):
        state, messages = monitor.transition({'snapshot': snap('old')}, None, 100, 21600, [])
        self.assertEqual(messages[0], 'Runner の IaC 外チェックに失敗しました（SSH・収集・形式のエラー。Agent の journal を確認）')
        self.assertEqual(state['snapshot'], snap('old'))
        self.assertEqual(monitor.transition(state, None, 101, 21600, [])[1], [])
        self.assertIn('Runner の IaC 外チェックに失敗しました', monitor.transition(state, None, 21700, 21600, [])[1][0])
        result, messages = monitor.transition(state, snap('new'), 21800, 21600, [])
        self.assertEqual(messages[0], 'Runner の IaC 外チェックが復旧しました')
        self.assertIn('追加 1 / 消滅 1', messages[1])
        self.assertFalse(result['failed'])
        for bad in ({}, {'version': 1, 'items': [1]}, {'version': 2, 'items': []}):
            with self.assertRaises(ValueError):
                monitor.validate(bad)

    def test_delivery_failure_preserves_state_and_ssh_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'runner-drift.json'
            original = json.dumps({'snapshot': snap('old')})
            path.write_text(original)
            config = dict(state_dir=directory, known_hosts='/fixture/known_hosts',
                          key='/fixture/key', user='runner-observer', host='fixture',
                          renotify=21600, excludes=[])
            with patch.object(monitor.subprocess, 'check_output', return_value=json.dumps(snap('new')).encode()) as ssh:
                with patch.object(monitor, 'notify', side_effect=RuntimeError('fixture')):
                    with self.assertRaises(RuntimeError):
                        monitor.run(config)
                self.assertEqual(path.read_text(), original)
                argv = ssh.call_args.args[0]
                self.assertIn('StrictHostKeyChecking=yes', argv)
                self.assertIn('IdentitiesOnly=yes', argv)
                with patch.object(monitor, 'notify') as notify:
                    self.assertEqual(monitor.run(config), 0)
                    self.assertIn('Runner: IaC の外で変化がありました', notify.call_args.args[0])
            with patch.object(monitor.subprocess, 'check_output', side_effect=subprocess.TimeoutExpired('ssh', 180)):
                with patch.object(monitor, 'notify') as notify:
                    self.assertEqual(monitor.run(config), 1)
                    self.assertIn('Runner の IaC 外チェックに失敗しました', notify.call_args.args[0])
                    self.assertEqual(json.loads(path.read_text())['snapshot'], snap('new'))

    def test_notice_limits_and_mentions(self):
        message = monitor.changes(snap(*('old' + '旧' * 16000 + str(i) for i in range(30))),
                                  snap(*('@everyone' + '新' * 16000 + str(i) for i in range(30))), [])[0]
        self.assertLess(len(message), 2000)
        self.assertLess(len(message.encode('utf-16-le')) // 2, 2000)
        lines = message.splitlines()
        self.assertEqual(lines[1], '```')
        self.assertEqual(lines[-1], '```')
        self.assertEqual(len(lines[2:-1]), 8)
        self.assertTrue(all(len(line) <= 220 for line in lines[2:-1]))
        self.assertTrue(all(line.endswith('…') for line in lines[2:5] + lines[6:9]))
        self.assertTrue(all(line.startswith('- ') for line in lines[6:10]))
        self.assertIn('+ … ほか 27 件（Agent の snapshot を確認）', message)
        self.assertIn('- … ほか 27 件（Agent の snapshot を確認）', message)
        with patch.dict(os.environ, {'OPERATOR_WEBHOOK_URL': 'https://fixture.invalid'}):
            with patch.object(monitor.urllib.request, 'urlopen') as send:
                monitor.notify(message)
                payload = json.loads(send.call_args.args[0].data)
                self.assertEqual(payload['allowed_mentions'], {'parse': []})

    def test_notice_sanitizes_names_and_preserves_hashes(self):
        digest = '0123456789abcdef' * 4
        controls = ''.join(chr(i) for i in (*range(32), *range(127, 160)) if i != 9)
        name = '日本語```\n\r' + controls
        item = f'unit\t{name}\tsha256={digest}'
        for previous, current, mark in ((snap(), snap(item), '+'), (snap(item), snap(), '-')):
            with self.subTest(mark=mark):
                message = monitor.changes(previous, current, [])[0]
                lines = message.splitlines()
                self.assertEqual(lines[1:], ['```',
                    f"{mark} unit  日本語'''??" + '?' * len(controls) + f'  sha256={digest}', '```'])
                self.assertEqual(message.count('```'), 2)
                self.assertNotIn('\t', message)
                self.assertNotIn('\\t', message)
        long_item = f'unit\t{"長" * 1000}\tsha256={digest}'
        new_long_item = f'unit\t{"新" * 1000}\tsha256={digest}'
        message = monitor.changes(snap(long_item), snap(new_long_item), [])[0]
        for line, mark in zip(message.splitlines()[2:4], ('+', '-')):
            self.assertTrue(line.startswith(f'{mark} unit  '))
            self.assertTrue(line.endswith(f'…  sha256={digest}'))
            self.assertEqual(len(line), 220)

    def test_listener_addresses(self):
        raw = '\n'.join(f'{proto} {state} 0 128 {address} *:*' for proto, state, address in (
            ('tcp', 'LISTEN', '127.0.0.1:1'), ('tcp', 'LISTEN', '[::1]:2'),
            ('tcp', 'LISTEN', '[::ffff:127.0.0.1]:3'),
            ('udp', 'UNCONN', '0.0.0.0:5'), ('tcp', 'LISTEN', '[::]:6'),
            ('tcp', 'LISTEN', '192.168.10.105:7')))
        self.assertEqual(collector.listeners(raw), {'listen\tudp\t0.0.0.0:5',
                          'listen\ttcp\t[::]:6', 'listen\ttcp\t192.168.10.105:7'})
        with self.assertRaises(ValueError):
            collector.listeners('broken')

    def test_collector_files_packages_and_checkouts(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            def write(name, text):
                path = home / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                return path
            unit = write('.config/systemd/user/mf.service', '[Service]\nExecStart=fixture')
            link = home / '.config/systemd/user/default.target.wants/mf.service'
            link.parent.mkdir()
            link.symlink_to('../mf.service')
            write('.config/systemd/user.control/mf.service.d/override.conf', 'fixture')
            write('.local/share/systemd/user/other.service', 'fixture')
            write('.npm/_npx/abc/package.json', '{"dependencies":{"pkg":"1.2.3"}}')
            write('.npm/_npx/abc/node_modules/pkg/package.json', '{"version":"1.2.3"}')
            write('.npmrc', 'prefix=' + str(home / 'prefix') + '\n//fixture/:_authToken=NEVER_EMIT\n')
            write('prefix/lib/node_modules/@scope/pkg/package.json', '{"name":"@scope/pkg","version":"2"}')
            write('prefix/lib/node_modules/npm/package.json', '{"name":"npm","version":"99"}')
            write('.local/bin/fixture', 'executable')
            write('.local/share/uv/tools/pkg/uv-receipt.toml', 'version="1"')
            write('.local/share/pipx/venvs/pkg/pipx_metadata.json', '{"fixture":1}')
            repo = home / 'repos/owner/homelab'
            (repo / '.git').mkdir(parents=True)
            linked = home / 'tasks/job/homelab'
            linked.mkdir(parents=True)
            (linked / '.git').write_text('gitdir: fixture')
            config = {'checkout_globs': [str(home / 'repos/*/homelab'), str(home / 'tasks/*/homelab')]}
            def fake(argv, _home):
                if argv[0].endswith('/ss'):
                    return b'tcp LISTEN 0 128 0.0.0.0:22 *:*\n'
                self.assertIn(str(repo), argv)
                self.assertIn('core.fsmonitor=false', argv)
                return b' M tracked\0?? untracked name\0R  new\0old\0'
            with patch.object(collector, 'command', side_effect=fake):
                result = collector.collect(home, config)
                items = '\n'.join(result['items'])
                self.assertIn('npx\tpkg\t1.2.3\tinstalled=1.2.3', items)
                self.assertIn('@scope/pkg\t2', items)
                self.assertNotIn('NEVER_EMIT', items)
                self.assertNotIn('\tnpm\t99', items)
                self.assertIn('default.target.wants/mf.service\tlink=../mf.service', items)
                self.assertIn('user.control', items)
                self.assertIn('tool-metadata', items)
                self.assertIn('untracked name', items)
                self.assertIn('from="old"', items)
                self.assertNotIn(str(linked), items)
                unit.write_text('changed')
                self.assertTrue(monitor.changes(result, collector.collect(home, config), []))
                unit.unlink()
                self.assertTrue(monitor.changes(result, collector.collect(home, config), []))

    def test_wiring(self):
        import yaml
        defaults = yaml.safe_load((ROLES / 'agent_ops/defaults/main.yml').read_text())
        self.assertEqual(defaults['agent_ops_runner_drift_on_calendar'], 'hourly')
        self.assertEqual(monitor.changes(snap(), snap('listen\ttcp\t[::]:22'),
                                        defaults['agent_ops_runner_drift_excludes']), [])
        runner = (ROLES / 'runner/tasks/inventory.yml').read_text()
        for required in ('restrict,from=', 'owner: root', '/usr/bin/python3 -I',
                         'validate: /usr/sbin/visudo'):
            self.assertIn(required, runner)
        self.assertNotIn('60-runner-observer.conf', runner)
        self.assertNotIn('Match User', runner)
        common = (ROLES / 'common/tasks/main.yml').read_text()
        for required in ('{% if runner_observer_user is defined %}',
                         'Match User {{ runner_observer_user }}',
                         'AuthorizedKeysFile /var/lib/runner-observer/authorized_keys',
                         'ForceCommand', 'DisableForwarding yes', 'PermitTTY no', 'PermitUserRC no'):
            self.assertIn(required, common)
        self.assertNotIn('permitlisten=', runner)
        self.assertNotIn('OPERATOR_WEBHOOK', runner)
        task = (ROLES / 'agent_ops/tasks/runner_drift.yml').read_text()
        self.assertIn('mode: \'0700\'', task)
        self.assertNotIn('agent_stack_ssh_key_dir', task)
        self.assertIn('runner_drift.yml', (ROLES / 'agent_ops/tasks/main.yml').read_text())
        self.assertIn('inventory.yml', (ROLES / 'runner/tasks/main.yml').read_text())
        main = yaml.safe_load((ROLES / 'runner/tasks/main.yml').read_text())
        imports = [task['ansible.builtin.import_tasks'] for task in main]
        self.assertLess(imports.index('chromium.yml'), imports.index('services.yml'))
        services = yaml.safe_load((ROLES / 'runner/tasks/services.yml').read_text())
        self.assertIn('ansible.builtin.package_facts', services[0])
        avahi = services[1]
        self.assertEqual(avahi['ansible.builtin.systemd_service'],
                         dict(name='{{ item }}', masked=True, state='stopped', enabled=False))
        self.assertEqual(avahi['loop'], ['avahi-daemon.socket', 'avahi-daemon.service'])
        self.assertEqual(avahi['when'], "'avahi-daemon' in ansible_facts.packages")
        self.assertIn('runner-drift-fixture', (ROOT / '.github/workflows/validate.yml').read_text())


if __name__ == '__main__':
    unittest.main()
