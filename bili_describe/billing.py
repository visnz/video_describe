from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .util import read_json, write_json


class ProviderError(RuntimeError):
    def __init__(self, message: str, code: str = '', status: int = 0):
        super().__init__(message)
        self.code, self.status = code, status

    @property
    def quota_exhausted(self) -> bool:
        return any(x in self.code.lower() for x in ('freetier', 'quotaexhaust', 'insufficientquota', 'quota.expired'))


class FreeQuotaUnavailable(RuntimeError):
    pass


class ModelPolicy:
    """Local quota snapshots are advisory; only server-side free-tier-only prevents silent billing."""
    def __init__(self, job: Path):
        self.job = job
        path = Path(os.environ.get('QUOTA_FILE', 'quota.local.json'))
        self.path = path
        self.config = read_json(path) if path.is_file() else {'models': {}, 'chains': {}}
        self.models = self.config.get('models', {})
        self.notified = set()
        self.mode = os.environ.get('BILLING_POLICY', 'warn')
        if self.mode not in ('warn', 'free-only'):
            raise ValueError('BILLING_POLICY 必须是 warn 或 free-only。')

    def state(self, model: str) -> str:
        info = self.models.get(model, {})
        status = info.get('status', 'unknown')
        expiry = info.get('expires_at')
        if status == 'free' and expiry:
            stamp = str(expiry)
            if 'T' not in stamp:
                stamp += 'T23:59:59+08:00'
            parsed = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            if parsed <= datetime.now(timezone.utc):
                return 'expired'
        if status == 'free' and info.get('remaining') is not None and info['remaining'] <= 0:
            return 'exhausted'
        return status

    def candidates(self, role: str, primary: str) -> list[str]:
        configured = self.config.get('chains', {}).get(role, [])
        names = list(dict.fromkeys([primary] + configured))
        usable = []
        for name in names:
            info = self.models.get(name, {})
            if name != primary and role not in info.get('roles', []):
                continue
            # Different ASR transports need different adapters; never replace a model name blindly.
            if role == 'asr' and info.get('transport', 'native-sse') != 'native-sse':
                continue
            usable.append(name)
        return sorted(usable, key=lambda name: self.state(name) != 'free')

    def before_network(self, model: str, role: str) -> str:
        status = self.state(model)
        if self.mode == 'free-only' and status != 'free':
            raise FreeQuotaUnavailable(f'{model} 没有登记有效的免费额度（{status}），免费限定模式不发起调用。')
        marker = (model, status)
        if marker not in self.notified:
            self.notified.add(marker)
            if status == 'free':
                message = f'{model}：优先使用登记的免费额度；实际余量由控制台确认。'
            else:
                reason = {'paid': '控制台未见免费额度', 'expired': '登记的免费额度已过期',
                          'exhausted': '免费额度已耗尽', 'unknown': '免费额度未确认'}.get(status, status)
                message = f'{model}：{reason}，本次可能按量计费。'
            print('[计费提示] ' + message, flush=True)
            self.event({'event': 'billing_notice', 'model': model, 'role': role,
                        'quota_status': status, 'message': message})
        return status

    def exhausted(self, model: str):
        info = self.models.setdefault(model, {})
        info['status'] = 'exhausted'
        if self.path.is_file() and self.path.name.endswith('.local.json'):
            write_json(self.path, self.config)
        self.event({'event': 'quota_exhausted', 'model': model})

    def switched(self, old: str, new: str, reason: str):
        print(f'[模型切换] {old} → {new}（{reason}）', flush=True)
        self.event({'event': 'model_switch', 'from': old, 'to': new, 'reason': reason})

    def event(self, event: dict):
        self.job.mkdir(parents=True, exist_ok=True)
        with (self.job / 'billing.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + '\n')
