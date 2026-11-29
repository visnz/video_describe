from __future__ import annotations

import html
import urllib.parse
from pathlib import Path

from .util import clock, read_json, write_text


def safe(text) -> str:
    return html.escape(str(text), quote=False).replace('\r', '').replace('\n', ' ')


def cell(text) -> str:
    return safe(text).replace('|', '\\|')


def source_links(item: dict) -> str:
    return ' · '.join(f'[{s}](evidence.md#{s.lower()})' for s in item.get('sources', [item['source']]))


def time_link(seconds: float, source_url: str, evidence_id: str = '') -> str:
    if source_url:
        parsed = urllib.parse.urlsplit(source_url)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        query['t'] = str(int(seconds))
        url = urllib.parse.urlunsplit(parsed._replace(query=urllib.parse.urlencode(query)))
        return f'[{clock(seconds)}]({url})'
    return f'[{clock(seconds)}](evidence.md#{evidence_id.lower()})' if evidence_id else clock(seconds)


def render_evidence(job: Path, segments: list[dict], manifest: dict) -> None:
    lines = ['# 原始证据', '', '转写与 OCR 可能有误。本文件保留来源，供教程核对。', '', '## 转写', '']
    if manifest.get('media_warnings'):
        lines[4:4] = ['媒体提示：' + safe(x) for x in manifest['media_warnings']] + ['']
    for row in segments:
        lines += [f'<a id="{row["id"].lower()}"></a>', '',
                  f'### {row["id"]} · {clock(row["start"])}–{clock(row["end"])}', '', safe(row['text']), '']
        if row.get('needs_review'):
            lines += ['待核对：' + safe(row.get('review_reason', '识别结果存在疑点')), '']
    lines += ['## 截图', '']
    ocr = read_json(job / 'ocr.json') if (job / 'ocr.json').exists() else {}
    for frame in manifest['frames']:
        lines += [f'<a id="{frame["id"].lower()}"></a>', '',
                  f'### {frame["id"]} · {clock(frame["time"])}', '',
                  f'![{clock(frame["time"])}]({frame["path"]})', '']
        if frame['id'] in ocr:
            lines += ['OCR：' + safe(ocr[frame['id']].get('text', '')), '']
    write_text(job / 'evidence.md', '\n'.join(lines))


def render_notes(job: Path, segments: list[dict], manifest: dict) -> None:
    lines = ['# ' + safe(Path(manifest['source_name']).stem) + ' · 原文笔记', '',
             '> 离线模式：仅整理字幕与截图，未经过 AI 步骤分析，不能视作已验证的操作教程。', '']
    for row in segments:
        lines += [f'## {clock(row["start"])}–{clock(row["end"])}', '', safe(row['text']), '']
        if manifest['frames']:
            frame = min(manifest['frames'], key=lambda x: abs(x['time'] - row['start']))
            lines += [f'![参考画面 {clock(frame["time"])}]({frame["path"]})', '']
    write_text(job / 'notes.md', '\n'.join(lines))


def render_document(job: Path, document: dict, mode: str, source_url: str = '') -> Path:
    source_url = source_url or document.get('source_url', '')
    manifest = read_json(job / 'manifest.json')
    rows = read_json(job / 'transcript.json')['segments']
    render_evidence(job, rows, manifest)
    if document.get('profile') == 'narrative':
        return render_narrative(job, document, mode, manifest, source_url)
    from .execution import render_checkpoints
    render_checkpoints(job,document,manifest)
    detailed = mode == 'detailed'
    if not detailed:
        if document.get('reproduction'):
            from .reproduction import render_handoff
            return render_handoff(job, document['reproduction'])
        return render_tutorial_summary(job, document, manifest, source_url)
    title = safe(Path(manifest['source_name']).stem)
    lines = [f'# {title} · {"详细教程" if detailed else "粗略总结"}', '',
             '> AI 整理，尚未逐步在 Blender 中验证。原始资料与疑点见文内引用。', '']
    if document.get('software', 'blender') != 'blender':
        lines[2] = '> AI 整理，尚未在目标软件中复现。参数和快速操作存在漏识别可能。'
    if document.get('reproduction'):
        lines += ['> 本文件保留中间过程与试错，不是最终搭建清单。[默认复现入口](summary.md)优先。', '']
    if document.get('demo'):
        lines += ['> 这是合成测试视频，供程序测试；不能据此评估真实 Blender 教程的识别质量。', '']
    lines += ['## 概览', '', safe(document.get('overview', '')), '',
              f'来源：{safe(manifest["source_name"])} · 时长 {clock(manifest["duration"])}', '']
    versions = sorted({c.get('software_version', '未知') for c in document['chapters']})
    lines += [safe(document.get('software', 'Blender')) + ' 版本：' + '、'.join(safe(x) for x in versions), '', '## 目录', '']
    for n, chapter in enumerate(document['chapters'], 1):
        lines += [f'{n}. [{safe(chapter.get("title", "章节"))}](#chapter-{n})']
    lines += ['']
    step_number, review = 0, []
    for n, chapter in enumerate(document['chapters'], 1):
        lines += [f'<a id="chapter-{n}"></a>', '', f'## {n}. {safe(chapter.get("title", "章节"))}', '',
                  safe(chapter.get('summary', '')), '']
        if chapter.get('prerequisites'):
            lines += ['前置条件：' + '；'.join(safe(x) for x in chapter['prerequisites']), '']
        review += [f'章节 {n}：{x}' for x in chapter.get('gaps', [])]
        for step in chapter['steps']:
            step_number += 1
            refs = step['evidence_ids']
            timestamp = time_link(step['start'], source_url, refs[0])
            label = {'observed': '来源直接支持', 'inferred': '包含推断', 'uncertain': '待核对'}[step['status']]
            span = timestamp + (' · 单帧观察（操作起止未知）' if step.get('time_kind') == 'point' else '–' + clock(step['end']))
            lines += [f'### {step_number}. {safe(step["title"])}', '',
                      f'{span} · {label}', '']
            if detailed:
                lines += ['开始状态：' + safe(step['state']), '']
            lines += [f'{i}. {safe(action)}' for i, action in enumerate(step['actions'], 1)] + ['']
            if detailed and step.get('supplemental_actions'):
                lines += ['实操补充（推断，需核对当前版本）：', '']
                lines += ['- ' + safe(x) for x in step['supplemental_actions']] + ['']
            if detailed and step['parameters']:
                lines += ['| 节点类型/显示名 | 属性全路径（路径类别） | 值 | 单位/基准/正方向 | 枚举文字 | 值类型/前提/模板 | 确认程度 | 时间点/帧号 |', '|---|---|---|---|---|---|---|---|']
                source_index={x['id']:x for x in manifest['frames']+rows}
                for p in step['parameters']:
                    path=p.get('property_path') or '未知；仅有显示名'
                    semantics=' / '.join(p.get(k) or '未知' for k in ('unit','reference','positive_direction'))
                    constraints='；'.join(p[k] for k in ('value_kind','depends_on','template_path','template_node_id') if p.get(k)) or '未知'
                    confidence={'visual':'画面确认','speech':'字幕／口述确认','unknown':'推测／未知'}.get(p.get('basis'),'未单列确认，见步骤')
                    times=' / '.join(clock(source_index[s].get('time',source_index[s].get('start',0))) for s in p.get('sources',[p['source']]) if s in source_index)
                    lines.append(f'| {cell(p.get("node_type", "未知")+" → "+p["name"])} | {cell(path)}（{cell(p.get("path_kind","unknown"))}） | {cell(p["value"])} | {cell(semantics)} | {cell(p.get("enum_label") or "未知/未记录")} | {cell(constraints)} | {confidence} | {times} · {source_links(p)} |')
                lines += ['']
            if detailed and step['connections']:
                lines += ['| 输出节点与插口 | 输入节点与插口 | 来源 |', '|---|---|---|']
                lines += [f'| {cell(p["from"])} | {cell(p["to"])} | {source_links(p)} |'
                          for p in step['connections']] + ['']
            if detailed:
                lines += ['预期结果：' + safe(step['result']), '']
            frames = [f for f in manifest['frames'] if f['id'] in refs]
            for frame in frames[:3 if detailed else 1]:
                lines += [f'![{safe(step["title"])} · {clock(frame["time"])}]({frame["path"]})', '']
            lines += ['证据：' + ' · '.join(f'[{x}](evidence.md#{x.lower()})' for x in refs), '']
            review += [f'步骤 {step_number}：{x}' for x in step['uncertainties']]
            if step['status'] != 'observed' and not step['uncertainties']:
                review.append(f'步骤 {step_number}：包含推断或缺少清晰证据。')
    lines += ['## 待核对', ''] + (['- ' + safe(x) for x in review] if review else ['暂无被程序或模型标记的疑点；这不代表已通过实践验证。']) + ['']
    if detailed:
        lines += ['## Agent 实践要求', '', '先按 [复现入口](summary.md) 的复刻约定执行；用 [阶段对照表](checkpoints.md) 逐段核对外观和进度。未列出的路径/单位/枚举仍是未知，不能自动补齐；实测调整与教程原值分开记录。', '']
    filename = 'tutorial.md' if detailed else 'summary.md'
    write_text(job / filename, '\n'.join(lines))
    return job / filename


def render_tutorial_summary(job: Path, document: dict, manifest: dict, source_url: str) -> Path:
    from .execution import execution_guide,feedback_guide
    lines = ['# ' + safe(Path(manifest['source_name']).stem) + ' · 粗略总结', '',
             safe(document.get('overview', '')), '',
             f'视频时长：{clock(manifest["duration"])}。本页用于理解思路；精确操作和参数请回查详细教程与原始证据。', '']
    if document.get('demo'):
        lines += ['> 合成测试资料，不代表真实教程识别效果。', '']
    lines += execution_guide()
    lines += ['[按章节查阶段图](checkpoints.md)', '']
    for n, chapter in enumerate(document['chapters'], 1):
        steps = chapter['steps']
        lines += [f'## {n}. {safe(chapter.get("title", "章节"))}', '', safe(chapter.get('summary', '')), '']
        if not steps:
            continue
        lines += ['视频位置：' + time_link(steps[0]['start'], source_url, steps[0]['evidence_ids'][0]), '',
                  '主要过程：' + '；'.join(safe(s['title']) for s in steps) + '。', '']
        ids = list(dict.fromkeys(x for s in steps for x in s['evidence_ids']))
        frames = [f for f in manifest['frames'] if f['id'] in ids]
        if frames:
            frame = frames[-1]
            lines += [f'![本段关键画面 · {clock(frame["time"])}]({frame["path"]})', '']
        uncertain = sum(s['status'] != 'observed' for s in steps)
        if uncertain:
            lines += [f'本段有 {uncertain} 个步骤包含待核对内容或推断。', '']
    lines += ['[查看原始转写与截图](evidence.md)', '']
    if (job / 'tutorial.md').exists():
        lines += ['[查看完整操作教程](tutorial.md)', '']
    result = job / 'summary.md'
    lines += feedback_guide()
    write_text(result, '\n'.join(lines))
    return result


def render_narrative(job: Path, document: dict, mode: str, manifest: dict, source_url: str) -> Path:
    detailed = mode == 'detailed'
    title = safe(Path(manifest['source_name']).stem)
    lines = [f'# {title} · {"详细叙事" if detailed else "叙事概览"}', '',
             '> 整理视频中的叙述与引用，保留讲述者推测；其中陈述尚未经过独立核实。', '',
             '## 内容概览', '', safe(document.get('overview', '')), '',
             f'来源：{safe(manifest["source_name"])} · 时长 {clock(manifest["duration"])}', '']
    if document.get('demo'):
        lines += ['> 合成测试资料，不是真实案件或影视剧情。', '']
    people = list(dict.fromkeys(p for c in document['chapters'] for p in c.get('people', [])))
    if people:
        lines += ['## 人物与组织', ''] + ['- ' + safe(p) for p in people] + ['']
    lines += ['## 目录', '']
    lines += [f'{i}. [{safe(c.get("title", "章节"))}](#chapter-{i})' for i, c in enumerate(document['chapters'], 1)] + ['']
    number, review = 0, []
    claims = {'narrator': '视频叙述', 'quoted_material': '视频引用材料', 'inference': '讲述者推测', 'unclear': '来源待核对'}
    for i, chapter in enumerate(document['chapters'], 1):
        lines += [f'<a id="chapter-{i}"></a>', '', f'## {i}. {safe(chapter.get("title", "章节"))}', '',
                  safe(chapter.get('summary', '')), '']
        review += [f'章节 {i}：{x}' for x in chapter.get('gaps', [])]
        for position, event in enumerate(chapter['steps']):
            number += 1
            refs = event['evidence_ids']
            lines += [f'### {number}. {safe(event["title"])}', '',
                      f'视频位置：{time_link(event["start"], source_url, refs[0])}–{clock(event["end"])} · {claims[event["claim_type"]]}', '']
            if detailed:
                lines += ['事件时间：' + safe(event.get('event_time', '未说明')), '',
                          '背景：' + safe(event['state']), '']
            lines += ['- ' + safe(x) for x in event['actions']] + ['']
            if detailed and event.get('important_details'):
                lines += ['关键细节与引用：', ''] + ['- ' + safe(x) for x in event['important_details']] + ['']
            if detailed and event.get('relations'):
                lines += ['关系与因果：', ''] + ['- ' + safe(x) for x in event['relations']] + ['']
            if detailed:
                lines += ['结果或转折：' + safe(event['result']), '']
            frames = [f for f in manifest['frames'] if f['id'] in refs]
            if detailed or position == 0:
                for frame in frames[:2 if detailed else 1]:
                    lines += [f'![视频画面 · {clock(frame["time"])}]({frame["path"]})', '']
            lines += ['来源：' + ' · '.join(f'[{x}](evidence.md#{x.lower()})' for x in refs), '']
            review += [f'事件 {number}：{x}' for x in event['uncertainties']]
    lines += ['## 疑点与未说明内容', ''] + (['- ' + safe(x) for x in review] if review else ['视频中未标记其他疑点；可通过来源引用继续核对。']) + ['']
    filename = 'narrative.md' if detailed else 'narrative-summary.md'
    write_text(job / filename, '\n'.join(lines))
    return job / filename
