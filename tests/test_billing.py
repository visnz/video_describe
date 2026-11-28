from __future__ import annotations

import io
import json
import os
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from bili_describe.billing import ModelPolicy
from bili_describe.providers import Cloud
from bili_describe.util import read_json, write_json
from test_core import response, temporary


class BillingTests(unittest.TestCase):
    def configure(self, root, models, chain):
        path = root / 'quota.local.json'
        write_json(path, {'models': models, 'chains': {'text': chain, 'vision': chain}})
        return {'QUOTA_FILE': str(path), 'BILLING_POLICY': 'free-only', 'DASHSCOPE_API_KEY': 'synthetic-key',
                'DASHSCOPE_HOST': 'https://example.test'}

    def test_expired_primary_uses_free_candidate(self):
        with temporary() as folder:
            root = Path(folder)
            env = self.configure(root, {'old': {'status': 'free', 'roles': ['text'], 'expires_at': '2000-01-01'},
                'new': {'status': 'free', 'roles': ['text']}}, ['old', 'new'])
            seen = []
            def transport(request, **kwargs):
                seen.append(json.loads(request.data)['model'])
                return response({'choices': [{'message': {'content': 'ok'}, 'finish_reason': 'stop'}]})
            with patch.dict(os.environ, env), patch('urllib.request.urlopen', side_effect=transport):
                text = Cloud(root).chat('old', [{'role': 'user', 'content': 'test'}], 'overview')
            self.assertEqual(text, 'ok')
            self.assertEqual(seen, ['new'])

    def test_quota_403_switches_and_marks_exhausted(self):
        with temporary() as folder:
            root = Path(folder)
            env = self.configure(root, {m: {'status': 'free', 'roles': ['text']} for m in ('a', 'b')}, ['a', 'b'])
            def transport(request, **kwargs):
                if json.loads(request.data)['model'] == 'a':
                    raise urllib.error.HTTPError('https://example.test', 403, 'quota', {},
                        io.BytesIO(json.dumps({'code': 'AllocationQuota.FreeTierOnly'}).encode()))
                return response({'choices': [{'message': {'content': 'fallback'}, 'finish_reason': 'stop'}]})
            with patch.dict(os.environ, env), patch('urllib.request.urlopen', side_effect=transport):
                text = Cloud(root).chat('a', [{'role': 'user', 'content': 'test'}], 'overview')
            self.assertEqual(text, 'fallback')
            self.assertEqual(read_json(root / 'quota.local.json')['models']['a']['status'], 'exhausted')

    def test_free_only_never_sends_paid_candidate(self):
        with temporary() as folder:
            root = Path(folder)
            env = self.configure(root, {'a': {'status': 'paid', 'roles': ['text']}}, ['a'])
            with patch.dict(os.environ, env), patch('urllib.request.urlopen') as transport:
                with self.assertRaisesRegex(RuntimeError, '没有可用'):
                    Cloud(root).chat('a', [{'role': 'user', 'content': 'test'}], 'overview')
                transport.assert_not_called()

    def test_warn_mode_announces_unconfirmed_or_paid_use(self):
        with temporary() as folder:
            root = Path(folder)
            env = self.configure(root, {'a': {'status': 'paid', 'roles': ['text']}}, ['a'])
            env['BILLING_POLICY'] = 'warn'
            output = io.StringIO()
            with patch.dict(os.environ, env), patch('urllib.request.urlopen', return_value=response(
                    {'choices': [{'message': {'content': 'ok'}, 'finish_reason': 'stop'}]})), redirect_stdout(output):
                Cloud(root).chat('a', [{'role': 'user', 'content': 'test'}], 'overview')
            self.assertIn('本次可能按量计费', output.getvalue())

    def test_wrong_capability_never_used_as_fallback(self):
        with temporary() as folder:
            root = Path(folder)
            env = self.configure(root, {'a': {'status': 'expired', 'roles': ['vision']},
                'text-only': {'status': 'free', 'roles': ['text']}}, ['text-only'])
            with patch.dict(os.environ, env):
                self.assertNotIn('text-only', ModelPolicy(root).candidates('vision', 'a'))

    def test_streamed_chat_ignores_reasoning_and_collects_answer(self):
        with temporary() as folder:
            root = Path(folder)
            env = self.configure(root, {'qwen3.8-omni-flash': {'status': 'free', 'roles': ['text']}}, [])
            events = [{'choices': [{'delta': {'reasoning_content': 'private reasoning'}, 'finish_reason': None}]},
                      {'choices': [{'delta': {'content': '{"ok":true}'}, 'finish_reason': None}]},
                      {'choices': [{'delta': {}, 'finish_reason': 'stop'}]}]
            raw = '\n\n'.join('data:' + json.dumps(e) for e in events)
            with patch.dict(os.environ, env), patch('urllib.request.urlopen', return_value=response(raw, 'text/event-stream')):
                text = Cloud(root).chat('qwen3.8-omni-flash', [{'role': 'user', 'content': 'test'}], 'overview')
            self.assertEqual(text, '{"ok":true}')
