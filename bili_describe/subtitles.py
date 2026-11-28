from __future__ import annotations

import html
import math
import re
from pathlib import Path

from .util import read_json


def timestamp(value: str) -> float:
    parts = value.replace(',', '.').split(':')
    if len(parts) not in (2, 3):
        raise ValueError(f'无法解析字幕时间：{value}')
    return sum(float(x) * 60 ** i for i, x in enumerate(reversed(parts)))


def normalize(rows: list[dict], duration: float, provider: str) -> list[dict]:
    result = []
    for row in rows:
        start, end = float(row['start']), float(row['end'])
        text = str(row['text']).strip()
        if not all(math.isfinite(x) for x in (start, end)) or start < 0 or end <= start:
            raise ValueError('字幕时间必须是有限数，且 0 <= start < end。')
        if start >= duration or end > duration + 2:
            raise ValueError('字幕超出视频长度；请检查是否匹配同一份视频。')
        if text:
            result.append({**row, 'start': start, 'end': min(end, duration), 'text': text,
                           'provider': provider})
    result.sort(key=lambda r: (r['start'], r['end']))
    for i, row in enumerate(result):
        row['id'] = f'T{i + 1:05}'
    if not result:
        raise ValueError('字幕/ASR 没有返回有效文字；不会生成空白教程。')
    return result


def parse_subtitles(path: Path, duration: float) -> list[dict]:
    if path.suffix.lower() == '.json':
        data = read_json(path)
        if isinstance(data, dict) and 'body' in data:  # Bilibili subtitle JSON
            rows = [{'start': x['from'], 'end': x['to'], 'text': x['content']} for x in data['body']]
        else:
            rows = data.get('segments', []) if isinstance(data, dict) else data
    else:
        content = path.read_text(encoding='utf-8-sig').replace('\r\n', '\n')
        rows = []
        pattern = r'(?m)^\s*((?:\d+:)?\d{2}:\d{2}[.,]\d{3})\s*-->\s*((?:\d+:)?\d{2}:\d{2}[.,]\d{3})[^\n]*\n([^\n]*(?:\n(?!\s*\n)[^\n]*)*)'
        for match in re.finditer(pattern, content):
            text = re.sub(r'<[^>]+>', '', match[3]).strip()
            rows.append({'start': timestamp(match[1]), 'end': timestamp(match[2]),
                         'text': html.unescape(text), 'timing': 'subtitle'})
    return normalize(rows, duration, 'sidecar')
