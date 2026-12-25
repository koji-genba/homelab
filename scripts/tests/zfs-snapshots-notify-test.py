#!/usr/bin/env python3
"""Fake sanoid and zpool, and local HTTP delivery; no secrets, ZFS or SSH involved."""
import contextlib
import http.server
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

FILES = Path(__file__).resolve().parents[2] / (
    'files/infrastructure/ansible/pve1/roles/zfs_snapshots/files')
sys.dont_write_bytecode = True


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace('-', '_'), str(FILES / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


sender = load('homelab-discord-send')
checker = load('homelab-snapshot-check')


class SenderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.webhook = Path(tmp.name) / 'webhook'
        self.commands = []

    def run_main(self, text):
        """Return the exit code and everything printed; record each argv."""
        actual_run = sender.subprocess.run

        def run(args, **kwargs):
            self.commands.append((args, kwargs.get('env')))
            return actual_run(args, **kwargs)

        printed = io.StringIO()
        with patch.object(sender, 'WEBHOOK_FILE', self.webhook), \
                patch.object(sender.subprocess, 'run', run), \
                patch.object(sender.sys, 'stdin', io.TextIOWrapper(io.BytesIO(text))), \
                contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            code = sender.main()
        return code, printed.getvalue()

    def deliver(self, text, status=204):
        received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                received.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(status)
                self.end_headers()

            def log_message(self, *args):
                pass

        with http.server.HTTPServer(('127.0.0.1', 0), Handler) as server:
            self.webhook.write_text(f'http://127.0.0.1:{server.server_port}/private-value\n')
            thread = threading.Thread(target=server.handle_request, daemon=True)
            thread.start()
            code, printed = self.run_main(text)
            thread.join(timeout=3)
        self.assertEqual(len(received), 1)
        self.assert_private(printed)
        return code, received[0]

    def assert_private(self, printed):
        self.assertNotIn('private-value', printed)
        self.assertNotIn('private-value', str(self.commands))

    def test_delivers_text_without_mentions(self):
        text = '@everyone "引用" \\ バックスラッシュ\n2 行目'
        code, payload = self.deliver(text.encode())
        self.assertEqual(code, 0)
        self.assertEqual(payload, {'content': text, 'allowed_mentions': {'parse': []}})

    def test_shortens_long_text(self):
        code, payload = self.deliver(('先頭' + 'あ' * 5000).encode())
        self.assertEqual(code, 0)
        self.assertEqual(len(payload['content']), 2000)
        self.assertTrue(payload['content'].startswith('先頭'))
        self.assertTrue(payload['content'].endswith('省略)'))

    def test_keeps_text_at_the_limit(self):
        _, payload = self.deliver(b'a' * 2000)
        self.assertEqual(payload['content'], 'a' * 2000)

    def test_http_error_fails(self):
        self.assertEqual(self.deliver(b'text', status=500)[0], 1)

    def test_failures_do_not_reveal_the_webhook(self):
        self.webhook.write_text('http://127.0.0.1:1/private-value')
        code, printed = self.run_main(b'text')
        self.assertEqual(code, 1)
        self.assertIn('失敗', printed)
        self.assert_private(printed)
        failure = sender.subprocess.TimeoutExpired('curl', 1, output='private-value')
        with patch.object(sender, 'shorten', side_effect=failure):
            code, printed = self.run_main(b'text')
        self.assertEqual(code, 1)
        self.assert_private(printed)

    def test_unusable_input_is_never_sent(self):
        for webhook in (None, '', 'http://127.0.0.1:1/private-value\nurl = x'):
            with self.subTest(webhook=webhook):
                if webhook is not None:
                    self.webhook.write_text(webhook)
                code, printed = self.run_main(b'text')
                self.assertEqual(code, 1)
                self.assert_private(printed)
        self.webhook.write_text('http://127.0.0.1:1/private-value')
        self.assertEqual(self.run_main(b' \n')[0], 1)
        self.assertEqual(self.commands, [])


class CheckerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.sent = self.tmp / 'sent'

    def script(self, name, body):
        path = self.tmp / name
        path.write_text('#!/bin/sh\n' + body)
        path.chmod(0o755)
        return str(path)

    def run_main(self, snapshots='echo OK', pools='echo "all pools are healthy"',
                 sender_exit=0, **overrides):
        sanoid = self.script('sanoid', f'''echo "$*" >> {self.tmp}/calls
case "$1" in
--monitor-snapshots) {snapshots} ;;
*) exit 99 ;;
esac
''')
        zpool = self.script('zpool', f'''test "$*" = 'status -x' && test "$LC_ALL" = C || exit 99
{pools}
''')
        send = self.script('send', f'cat >> {self.sent}\nexit {sender_exit}\n')
        values = {'SANOID': sanoid, 'ZPOOL': zpool, 'SENDER': send, **overrides}
        with patch.multiple(checker, **values), \
                contextlib.redirect_stdout(io.StringIO()) as printed, \
                contextlib.redirect_stderr(printed):
            code = checker.main()
        return code, self.sent.read_text() if self.sent.exists() else None

    def test_healthy_state_sends_nothing(self):
        self.assertEqual(self.run_main(), (0, None))
        # sanoid's own cache and locks stay untouched.
        calls = (self.tmp / 'calls').read_text()
        self.assertRegex(calls, r'^--monitor-snapshots --cache-dir=\S+ --run-dir=\S+\n$')

    def test_warning_and_critical_are_sent(self):
        for exit_code, level in ((1, 'WARN'), (2, 'CRIT')):
            with self.subTest(level=level):
                self.sent.unlink(missing_ok=True)
                code, sent = self.run_main(
                    snapshots=f'echo "{level}: pool/data is old"; exit {exit_code}')
                self.assertEqual(code, 0)
                self.assertIn('スナップショットの新しさ', sent)
                self.assertIn(f'終了コード {exit_code}\n{level}: pool/data is old', sent)
                self.assertNotIn('pool の状態', sent)

    def test_both_problems_fit_in_one_message(self):
        code, sent = self.run_main(
            snapshots='head -c 5000 /dev/zero | tr "\\0" x; exit 2',
            pools='echo "state: DEGRADED"')
        self.assertEqual(code, 0)
        self.assertIn('スナップショットの新しさ', sent)
        self.assertIn('state: DEGRADED', sent)
        self.assertLess(len(sent), sender.LIMIT)

    def test_unexpected_exit_is_sent(self):
        _, sent = self.run_main(snapshots='echo "FATAL: bad config" >&2; exit 255')
        self.assertIn('終了コード 255\nFATAL: bad config', sent)

    def test_any_other_pool_status_is_sent(self):
        cases = {
            '【ZFS pool の状態】\npool: tank': 'echo "  pool: tank"; echo " state: DEGRADED"',
            'no pools available': 'echo "no pools available"',
            '(出力なし)': 'true',
            '終了コード 1\nall pools are healthy': 'echo "all pools are healthy"; exit 1',
            'pool: extra': 'echo "all pools are healthy"; echo "pool: extra"',
        }
        for expected, pools in cases.items():
            with self.subTest(expected=expected):
                self.sent.unlink(missing_ok=True)
                code, sent = self.run_main(pools=pools)
                self.assertEqual(code, 0)
                self.assertIn('ZFS pool の状態', sent)
                self.assertIn(expected, sent)
                self.assertNotIn('終了コード 0', sent)
                self.assertNotIn('スナップショットの新しさ', sent)

    def test_missing_commands_are_sent(self):
        missing = str(self.tmp / 'missing')
        code, sent = self.run_main(SANOID=missing, ZPOOL=missing)
        self.assertEqual(code, 0)
        self.assertEqual(sent.count(f'{missing} を実行できません'), 2)

    def test_timeout_is_sent(self):
        code, sent = self.run_main(snapshots='exec sleep 30', pools='exec sleep 30', TIMEOUT=0.5)
        self.assertEqual(code, 0)
        self.assertEqual(sent.count('秒以内に終わりませんでした'), 2)

    def test_delivery_failure_is_nonzero(self):
        self.assertEqual(self.run_main(snapshots='exit 2', sender_exit=1)[0], 1)
        self.assertEqual(self.run_main(snapshots='exit 2',
                                       SENDER=str(self.tmp / 'missing'))[0], 1)


if __name__ == '__main__':
    unittest.main()
