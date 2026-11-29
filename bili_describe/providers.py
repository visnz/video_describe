from __future__ import annotations

import base64
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .billing import FreeQuotaUnavailable, ModelPolicy, ProviderError
from .media import audio_chunk
from .subtitles import normalize, parse_subtitles
from .util import digest, file_hash, read_json, write_json


def require_key() -> str:
    key = os.environ.get('DASHSCOPE_API_KEY', '').strip()
    if not key:
        raise ValueError('尚未配置 DASHSCOPE_API_KEY。将 .env.example 复制为 .env 后填写；离线可用 demo 或 --no-ai。')
    return key


def host() -> str:
    value = os.environ.get('DASHSCOPE_HOST', 'https://dashscope.aliyuncs.com').rstrip('/')
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme != 'https' or not parsed.netloc or parsed.path or parsed.query or parsed.username:
        raise ValueError('DASHSCOPE_HOST 应为 HTTPS 域名，不带 /api/v1 或 /compatible-mode/v1。')
    return value


def data_uri(path: Path, mime: str) -> str:
    return f'data:{mime};base64,' + base64.b64encode(path.read_bytes()).decode('ascii')


def parse_object(text: str) -> dict:
    text = text.strip()
    if text.startswith('```'):
        text = text.split('\n', 1)[1].rsplit('```', 1)[0].strip()
    result = json.loads(text)
    if not isinstance(result, dict):
        raise ValueError('模型必须返回 JSON 对象。')
    return result


def decode_sse(raw: str) -> list[dict]:
    events, data = [], []
    for line in raw.replace('\r\n', '\n').split('\n') + ['']:
        if not line:
            if data:
                text = '\n'.join(data)
                if text != '[DONE]':
                    events.append(json.loads(text))
                data = []
        elif line.startswith('data:'):
            data.append(line[5:].lstrip(' '))
    if not events:
        raise ValueError('语音接口没有返回可解析的 SSE 事件。')
    return events


class Cloud:
    def __init__(self, job: Path, max_calls: int = 160, refresh: bool = False,
                 budget: dict | None = None):
        self.job, self.max_calls, self.refresh = job, max_calls, refresh
        self.budget = budget if budget is not None else {'calls': 0, 'hits': 0}
        self.policy = ModelPolicy(job)

    def request(self, path: str, payload: dict, label: str, sse: bool = False) -> dict:
        role = None
        if path.endswith('/chat/completions'):
            role = 'vision' if any(isinstance(m.get('content'), list) and any(
                c.get('type') == 'image_url' for c in m['content']) for m in payload.get('messages', [])) else 'text'
        elif '/multimodal-generation/' in path and 'asr' in payload.get('model', ''):
            role = 'asr'
        if not role:
            return self._request_one(path, payload, label, sse)
        primary, last_error = payload['model'], None
        for model in self.policy.candidates(role, primary):
            if model != primary:
                self.policy.switched(primary, model, '优先免费候选或原模型额度不足')
            candidate = {**payload, 'model': model}
            if model == 'qwen4-max' and label in ('analyze', 'refine', 'handoff'):
                candidate['response_format'] = {'type': 'json_object'}
                if label == 'handoff':
                    candidate['max_tokens'] = 24000
            if role in ('text', 'vision'):
                if model == 'qwen3.8-omni-flash':
                    candidate.pop('enable_thinking', None)
                    candidate.update(stream=True, reasoning_effort='none', stream_options={'include_usage': True})
                else:
                    candidate.update(stream=False)
                    candidate.pop('stream_options', None)
            try:
                return self._request_one(path, candidate, label, sse, role)
            except FreeQuotaUnavailable as exc:
                last_error = exc
                continue
            except ProviderError as exc:
                if not exc.quota_exhausted:
                    raise
                self.policy.exhausted(model)
                last_error = exc
        raise RuntimeError('没有可用的同能力模型。额度可能已耗尽/过期；缓存保留。' +
                           (f' 原因：{last_error}' if last_error else ''))

    def _request_one(self, path: str, payload: dict, label: str, sse: bool = False, role: str | None = None) -> dict:
        endpoint = host() + path
        key = digest({'endpoint': endpoint, 'payload': payload, 'sse': sse, 'protocol': 2})
        cache = self.job / 'cache' / f'{key}.json'
        if cache.exists() and not self.refresh:
            try:
                value = read_json(cache)
                self.budget['hits'] += 1
                from .api_audit import record
                record(self.job,payload.get('model',''),label,'cache_hit')
                return value
            except (json.JSONDecodeError, UnicodeError):
                cache.rename(cache.with_suffix('.corrupt'))
        quota_status = self.policy.before_network(payload['model'], role) if role else 'not-applicable'
        api_key = require_key()
        request = urllib.request.Request(endpoint, json.dumps(payload).encode('utf-8'),
            {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + api_key,
             'X-DashScope-SSE': 'enable' if sse else 'disable'})
        for attempt in range(3):
            if self.budget['calls'] >= self.max_calls:
                raise RuntimeError('达到 --max-calls 云请求上限。已完成结果保留，可提高上限后继续。')
            self.budget['calls'] += 1
            started=time.time()
            from .api_audit import record
            call_id=record(self.job,payload.get('model',''),label,'started')
            try:
                with urllib.request.urlopen(request, timeout=float(os.environ.get('API_TIMEOUT', '240'))) as response:
                    raw = response.read().decode('utf-8')
                    content_type = response.headers.get('Content-Type', '')
                is_sse = 'event-stream' in content_type or raw.lstrip().startswith(('data:', 'id:', 'event:'))
                events = decode_sse(raw) if is_sse else None
                value = {'events': events} if events is not None else json.loads(raw)
                for event in events or [value]:
                    if event.get('code'):
                        code = re.sub(r'[^A-Za-z0-9_.-]', '', str(event['code']))[:80]
                        record(self.job,payload.get('model',''),label,'provider_error',started=started,call_id=call_id)
                        raise ProviderError(f'{label} 业务错误：{code}。检查模型授权、地域和音频规格。', code=code)
                write_json(cache, value)
                record(self.job,payload.get('model',''),label,'success',[x.get('usage',{}) for x in events] if events else value.get('usage',{}),started,200,call_id)
                with (self.job / 'usage.jsonl').open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps({'stage': label, 'model': payload.get('model'),
                        'usage': [x.get('usage', {}) for x in events] if events else value.get('usage', {}),
                        'cache_key': key, 'quota_status': quota_status}, ensure_ascii=False) + '\n')
                return value
            except urllib.error.HTTPError as exc:
                record(self.job,payload.get('model',''),label,'http_error',started=started,http_status=exc.code,call_id=call_id)
                code = ''
                try:
                    body = json.loads(exc.read(65536))
                    code = str(body.get('code') or (body.get('error') or {}).get('code') or '')
                    code = re.sub(r'[^A-Za-z0-9_.-]', '', code)[:80]
                except (ValueError, AttributeError):
                    pass
                if ProviderError('', code=code).quota_exhausted:
                    raise ProviderError(f'{label}：免费额度用尽或已过期（{code}）。', code, exc.code) from None
                if exc.code in (429, 502, 503, 504) and attempt < 2:
                    print(f'  {label} 暂时繁忙（HTTP {exc.code}），稍后重试…', flush=True)
                    time.sleep(2 ** attempt)
                    continue
                hint = {401: '密钥无效或地域不匹配', 403: '缺少模型权限', 402: '检查余额与计费',
                        429: '限流或配额不足', 400: '模型或请求参数不匹配'}.get(exc.code, '服务请求失败')
                raise ProviderError(f'{label} HTTP {exc.code}：{hint}。已完成片段可继续复用。', code, exc.code) from None
            except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError):
                record(self.job,payload.get('model',''),label,'network_error_or_timeout',started=started,call_id=call_id)
                raise RuntimeError(f'{label} 网络失败或超时。检查代理后重跑；本次请求可能已计费。') from None
            except (ValueError, ProviderError):
                record(self.job,payload.get('model',''),label,'provider_or_response_error',started=started,call_id=call_id)
                raise
        raise RuntimeError('请求失败。')

    def chat(self, model: str, messages: list[dict], label: str) -> str:
        response = self.request('/compatible-mode/v1/chat/completions',
            {'model': model, 'messages': messages, 'stream': False,
             'temperature': 0.1, 'max_tokens': 12000, 'enable_thinking': False}, label)
        if response.get('events'):
            pieces, finished = [], False
            for event in response['events']:
                for choice in event.get('choices', []):
                    if choice.get('finish_reason') == 'length':
                        raise ValueError(f'{label} 输出被截断。')
                    finished = finished or choice.get('finish_reason') is not None
                    text = choice.get('delta', {}).get('content')
                    if isinstance(text, str):
                        pieces.append(text)
            if not finished or not ''.join(pieces).strip():
                raise ValueError(f'{label} 流式响应不完整。')
            return ''.join(pieces)
        choices = response.get('choices') or []
        if not choices:
            raise ValueError(f'{label} 没有返回 choices。')
        if choices[0].get('finish_reason') == 'length':
            raise ValueError(f'{label} 输出被截断，请调小 --window 后重试。')
        content = choices[0].get('message', {}).get('content')
        if not isinstance(content, str) or not content.strip():
            raise ValueError(f'{label} 没有返回有效文字。')
        return content


def caption_path(video: Path, explicit: Path | None) -> Path | None:
    if explicit:
        return explicit.resolve(strict=True)
    exact = next((video.with_suffix(s) for s in ('.srt', '.vtt', '.json') if video.with_suffix(s).is_file()), None)
    if exact:
        return exact
    matches = [p for p in video.parent.iterdir() if p.name.startswith(video.stem + '.') and p.suffix in ('.srt', '.vtt')]
    return next(iter(sorted(matches, key=lambda p: ('zh' not in p.name.lower(), p.name))), None)


def speech_rows(response: dict, offset: float, duration: float) -> list[dict]:
    events = response.get('events') or [response]
    final, cumulative = {}, ''
    for event in events:
        output = event.get('output', {})
        cumulative = output.get('text') or cumulative
        for sentence in output.get('sentences') or [output.get('sentence', {})]:
            if sentence.get('sentence_end') is False or 'end_time' not in sentence:
                continue
            key = (sentence.get('channel_id', 0), sentence.get('sentence_id', sentence.get('begin_time', 0)))
            final[key] = sentence
    rows = []
    for sentence in sorted(final.values(), key=lambda x: x.get('begin_time', 0)):
        start, end = sentence.get('begin_time', 0) / 1000, sentence['end_time'] / 1000
        if end <= start or start >= duration:
            continue
        words = [{**w, 'begin_time': w['begin_time'] + round(offset * 1000),
                  'end_time': w['end_time'] + round(offset * 1000)} for w in sentence.get('words', [])
                 if 'begin_time' in w and 'end_time' in w]
        rows.append({'start': offset + start, 'end': offset + min(end, duration),
                     'text': sentence.get('text', ''), 'words': words, 'timing': 'utterance'})
    compact = lambda t: ''.join(c for c in t if c.isalnum()).casefold()
    if cumulative.strip() and compact(''.join(x['text'] for x in rows)) != compact(cumulative):
        # Fun-ASR-Flash can return cumulative sentence.text AND cumulative words on each
        # completed event, even while sentence_id increments. Use the final complete word
        # alignment once, rather than concatenating overlapping cumulative prefixes.
        complete = [s for s in final.values() if compact(s.get('text', '')) == compact(cumulative)
                    and s.get('words')]
        if complete:
            sentence = max(complete, key=lambda s: len(s['words']))
            words = [w for w in sentence['words'] if 'begin_time' in w and 'end_time' in w]
            word_text = ''.join(w.get('text', '') + w.get('punctuation', '') for w in words)
            if words and compact(word_text) == compact(cumulative):
                return group_aligned_words(words, offset, duration)
        return [{'start': offset, 'end': offset + duration, 'text': cumulative,
                 'timing': 'coarse-chunk', 'needs_review': True,
                 'review_reason': '完整文字与逐句时间戳不一致，保留全文并使用片段时间范围。'}]
    return rows


def group_aligned_words(words: list[dict], offset: float, duration: float) -> list[dict]:
    rows, group = [], []

    def flush():
        if not group:
            return
        start = group[0]['begin_time'] / 1000
        end = min(group[-1]['end_time'] / 1000, duration)
        if 0 <= start < end:
            rows.append({'start': offset + start, 'end': offset + end,
                'text': ''.join(w.get('text', '') + w.get('punctuation', '') for w in group),
                'words': [{**w, 'begin_time': w['begin_time'] + round(offset * 1000),
                           'end_time': w['end_time'] + round(offset * 1000)} for w in group],
                'timing': 'word-aligned'})
        group.clear()

    for word in words:
        if group and word['begin_time'] - group[-1]['end_time'] > 1200:
            flush()
        group.append(word)
        if (any(p in word.get('punctuation', '') for p in '。！？!?；;')
                or group[-1]['end_time'] - group[0]['begin_time'] >= 12000):
            flush()
    flush()
    return rows


def transcribe(job: Path, cloud: Cloud, provider: str = 'auto', captions: Path | None = None,
               glossary: dict | None = None) -> list[dict]:
    manifest = read_json(job / 'manifest.json')
    if provider == 'visual' or (provider == 'auto' and not manifest['has_audio'] and
                               not caption_path(Path(manifest['source_path']), captions)):
        # An empty transcript means no speech evidence. Never transcribe music or invent narration.
        target = job / 'transcript.json'
        if target.exists():
            previous = read_json(target)
            if previous.get('provider') != 'visual':
                write_json(job / 'transcripts' / f'{digest(previous)}.json', previous)
        write_json(target, {'key': digest({'source': manifest['sha256'], 'provider': 'visual'}),
                            'provider': 'visual', 'segments': [],
                            'note': '纯画面模式，无字幕或口述证据；未调用 ASR。'})
        return []
    subtitles = caption_path(Path(manifest['source_path']), captions) if provider != 'bailian' else None
    selected = 'captions' if subtitles and provider in ('auto', 'captions') else 'bailian'
    if provider == 'captions' and not subtitles:
        raise ValueError('没有同名字幕；请通过 --captions 指定 SRT/VTT/B站 JSON。')
    glossary = glossary or {}
    key = digest({'source': manifest['sha256'], 'captions': file_hash(subtitles) if subtitles else None,
                  'provider': selected, 'model': os.environ.get('ASR_MODEL', 'qwen-audio-3.1-asr-flash'),
                  'host': host(), 'vocabulary': os.environ.get('ASR_VOCABULARY_ID', ''),
                  'glossary': glossary, 'protocol': 4})
    target = job / 'transcript.json'
    if target.exists() and not cloud.refresh:
        previous = read_json(target)
        if previous.get('key') == key:
            print('复用转写缓存。', flush=True)
            return previous['segments']
    if selected == 'captions':
        rows = parse_subtitles(subtitles, manifest['duration'])
    else:
        if not manifest['has_audio']:
            raise ValueError('视频没有音轨。请提供字幕或仅运行 prepare。')
        require_key()
        rows, duration = [], manifest['duration']
        terms = '，'.join(glossary.get('terms', []))[:400]
        for start in range(0, int(duration) + 1, 180):
            if start >= duration:
                break
            length = min(180, duration - start)
            print(f'语音识别 {start:.0f}–{start + length:.0f}s / {duration:.0f}s', flush=True)
            chunk = audio_chunk(job, start, length)
            messages = []
            if terms:
                messages.append({'role': 'user', 'content': [{'type': 'input_text', 'text': terms}]})
            messages.append({'role': 'user', 'content': [{'type': 'input_audio',
                'input_audio': {'data': data_uri(chunk, 'audio/wav')}}]})
            parameters = {'format': 'wav', 'sample_rate': '16000'}
            if os.environ.get('ASR_VOCABULARY_ID'):
                parameters['vocabulary_id'] = os.environ['ASR_VOCABULARY_ID']
            response = cloud.request('/api/v1/services/aigc/multimodal-generation/generation',
                {'model': os.environ.get('ASR_MODEL', 'qwen-audio-3.1-asr-flash'),
                 'input': {'messages': messages}, 'parameters': parameters}, 'asr', sse=True)
            rows.extend(speech_rows(response, start, length))
        rows = normalize(rows, duration, selected)
    if target.exists():
        previous = read_json(target)
        if previous.get('key') != key:
            write_json(job / 'transcripts' / f'{digest(previous)}.json', previous)
    write_json(target, {'key': key, 'provider': selected, 'segments': rows,
                        'note': '原始转写保留。教程中的术语修正不覆盖原话。'})
    return rows
