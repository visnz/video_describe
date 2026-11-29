"""Evidence-bound final-state handoff. Never infer an interface from a node's position."""
from __future__ import annotations

import copy
import json
import math
import re
from collections import defaultdict
from pathlib import Path

from .util import clock, read_json, write_json

LABELS = {'visual': '画面确认', 'speech': '字幕／口述确认', 'unknown': '推测／未知'}
STATES = {'final', 'earlier', 'temporary', 'unknown'}

# Partial, version-scoped public display names, NOT internal socket identifiers.
# Docs: docs.blender.org/manual/en/4.0/render/shader_nodes/{vector/bump,
# vector/mapping,textures/noise,converter/color_ramp,shader/principled}.html
CONTRACTS = {
    'Texture Coordinate': ({'inputs': {}, 'outputs': dict.fromkeys(
        ('Generated', 'Normal', 'UV', 'Object', 'Camera', 'Window', 'Reflection'), 'vector')}),
    'Mapping': {'inputs': dict.fromkeys(('Vector', 'Location', 'Rotation', 'Scale'), 'vector'),
                'outputs': {'Vector': 'vector'}},
    'Noise Texture': {'inputs': {'Vector': 'vector', **dict.fromkeys(
        ('W', 'Scale', 'Detail', 'Roughness', 'Lacunarity', 'Distortion'), 'float')},
        'outputs': {'Fac': 'float', 'Color': 'color'}},
    'Color Ramp': {'inputs': {'Fac': 'float'}, 'outputs': {'Color': 'color', 'Alpha': 'float'}},
    'Bump': {'inputs': {'Strength': 'float', 'Distance': 'float', 'Height': 'float', 'Normal': 'vector'},
             'outputs': {'Normal': 'vector'}},
    'Principled BSDF': {'inputs': {'Base Color': 'color', 'Metallic': 'float', 'Roughness': 'float',
        'IOR': 'float', 'Alpha': 'float', 'Normal': 'vector', 'Transmission Weight': 'float'},
        'outputs': {'BSDF': 'shader'}, 'partial': True},
    'Material Output': {'inputs': {'Surface': 'shader', 'Volume': 'shader', 'Displacement': 'vector'},
                        'outputs': {}},
}


def evidence_index(job: Path) -> dict:
    manifest = read_json(job / 'manifest.json')
    transcript = read_json(job / 'transcript.json')['segments']
    return {x['id']: x for x in manifest['frames'] + transcript}


def check_fact(value: dict, evidence: dict) -> dict:
    if not isinstance(value, dict) or not isinstance(value.get('value'), str):
        raise ValueError('结论必须包含原始 value 文字。')
    item = copy.deepcopy(value)
    basis, ids = item.get('basis'), item.get('evidence_ids')
    if basis not in LABELS or not isinstance(ids, list) or any(x not in evidence for x in ids):
        raise ValueError('结论的确认类别或证据 ID 无效。')
    if basis != 'unknown' and not ids:
        raise ValueError('确认结论缺少证据。')
    if basis == 'visual' and not any('time' in evidence[x] for x in ids):
        raise ValueError('画面确认不能只引用字幕。')
    if basis == 'speech' and not any('text' in evidence[x] for x in ids):
        raise ValueError('口述确认不能只引用截图。')
    at = item.get('at')
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at) or at < 0:
        raise ValueError('结论时间无效。')
    if ids and not any(evidence[x].get('start', evidence[x].get('time', 0)) - .01 <= at <=
                       evidence[x].get('end', evidence[x].get('time', 0)) + .01 for x in ids):
        raise ValueError('结论时间不在所引证据范围内。')
    if item.get('state') not in STATES:
        raise ValueError('结论必须区分 final/earlier/temporary/unknown。')
    if basis == 'unknown':
        item['state'] = 'unknown'
    # A color reading must preserve the picker mode, channel, encoding and numeric range.
    if item.get('is_color'):
        rep = item.get('representation')
        if not isinstance(rep, dict) or not all(isinstance(rep.get(k), str) for k in
                ('raw', 'model', 'channel', 'encoding', 'range')):
            raise ValueError('颜色必须保留 raw/model/channel/encoding/range；未知请写 unknown。')
        if item.get('converted_value'):
            raise ValueError('复现入口不接受自动换算颜色；请保留原始读数。')
        if rep['model'].upper() == 'HSV' and re.search(r'RGB|#[0-9A-Fa-f]{6}\b', item['value'], re.I):
            raise ValueError('HSV 原读数中混入 RGB/Hex 结论；不能自动换算或补全。')
    return item


def latest_observations(items: list[dict], key, issues: list[str]) -> list[dict]:
    groups = defaultdict(list)
    for item in items:
        if item['state'] != 'temporary':
            groups[key(item)].append(item)
    result = []
    for name, rows in groups.items():
        rows.sort(key=lambda x: x['at'])
        last = copy.deepcopy(rows[-1])
        tied = [x for x in rows if x['at'] == last['at']]
        if len({x['value'] for x in tied}) > 1:
            issues.append(f'{name}：同一时刻存在冲突，未选择其中一个值。')
            last.update(basis='unknown', state='unknown', value='冲突：' + ' / '.join(x['value'] for x in tied),
                        evidence_ids=list(dict.fromkeys(s for x in tied for s in x['evidence_ids'])))
        last['history'] = rows[:-1]
        result.append(last)
    return result


def build_handoff(raw: dict, evidence: dict, software: str = 'blender') -> dict:
    """Quarantine bad claims rather than promoting them to executable instructions."""
    if not isinstance(raw, dict):
        raise ValueError('复现规格必须为对象。')
    issues, nodes = [], {}
    result = {'format_version': 1, 'software': software, 'software_version': str(raw.get('software_version', 'unknown')),
              'nodes': [], 'links': [], 'environment': [], 'resources': [], 'steps': [], 'unknowns': [],
              'screenshots': [], 'issues': issues, 'appearance': [], 'animation': [], 'hierarchy': [],
              'verification': {'blender_executed': False, 'scope': '仅证据与结构校验，未执行教程'}}

    def accept(item, label):
        try:
            return check_fact(item, evidence)
        except (ValueError, TypeError, KeyError) as exc:
            issues.append(f'{label}：{exc}')
            return None

    result['goal'] = accept(raw.get('goal'), '目标') or {
        'value': '目标待核对', 'basis': 'unknown', 'evidence_ids': [], 'at': 0, 'state': 'unknown'}
    for field in ('environment', 'resources', 'steps', 'unknowns', 'appearance', 'animation'):
        for item in raw.get(field, []):
            checked = accept(item, field)
            if checked:
                result[field].append(checked)
    version_supported = bool(re.search(r'(?<!\d)4\.0(?:\D|$)', result['software_version']))
    for node in raw.get('nodes', []):
        node_id = node.get('id', '')
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', node_id) or node_id in nodes:
            issues.append('节点 ID 重复或无效；该节点未进入复现表。')
            continue
        identity = accept(node.get('identity'), f'{node_id} 身份')
        if not identity:
            continue
        record = {'id': node_id, 'type': str(node.get('type', 'unknown')), 'identity': identity, 'settings': []}
        if 'template' in node:
            record['template']=accept(node['template'],f'{node_id} 模板来源')
        valid_settings, invalid_settings = [], set()
        for setting in node.get('settings', []):
            if re.search(r'color|颜色', str(setting.get('name', '')), re.I):
                setting = {**setting, 'is_color': True}
            checked = accept(setting, f'{node_id}.{setting.get("name", "?")}')
            if not checked:
                invalid_settings.add(setting.get('name'))
                continue
            name = checked.get('name')
            if not isinstance(name, str) or not name:
                issues.append(f'{node_id} 参数缺少所属字段。')
                continue
            for field in ('address','measurement','enum_label','value_kind','dependency'):
                if field in checked:
                    metadata=accept(checked[field],f'{node_id}.{name} {field}')
                    if field=='address' and metadata and (not metadata['value'].strip() or metadata.get('kind','unknown') not in ('ui_path','file_key','api_key','unknown')):
                        issues.append(f'{node_id}.{name}：属性路径类别未知。')
                        metadata=None
                    checked[field]=metadata or {'value':'未知；原定位元数据未通过证据校验','basis':'unknown','state':'unknown','at':checked['at'],'evidence_ids':[]}
            if software == 'blender' and version_supported:
                contract = CONTRACTS.get(record['type'])
                if contract and name in contract['inputs'] and contract['inputs'][name] == 'vector':
                    if checked['basis'] != 'unknown' and not checked.get('linked'):
                        numbers = re.findall(r'[-+]?\d+(?:\.\d+)?', checked['value'])
                        if len(numbers) != 3:
                            issues.append(f'{node_id}.{name}：向量应有三个分量；原读数 {checked["value"]} 已隔离。')
                            invalid_settings.add(name)
                            continue
            valid_settings.append(checked)
        record['settings'] = latest_observations([x for x in valid_settings if x['name'] not in invalid_settings],
                                                  lambda x: x.get('address',{}).get('value') if x.get('address',{}).get('basis') in ('visual','speech') else x['name'], issues)
        nodes[node_id] = record
        result['nodes'].append(record)

    candidates, invalid_targets = [], set()
    for link in raw.get('links', []):
        checked = accept(link, '连线')
        if not checked:
            if isinstance(link, dict) and isinstance(link.get('to_node'), str) and isinstance(link.get('to_socket'), str):
                invalid_targets.add((link['to_node'], link['to_socket']))
            continue
        target = checked.get('to_node'), checked.get('to_socket')
        if target[0] not in nodes or not isinstance(target[1], str) or not target[1]:
            issues.append('连线目标节点或端口身份未知，未进入最终连接表。')
            continue
        if checked.get('op', 'connect') not in ('connect', 'disconnect', 'unknown'):
            issues.append('未知的连线操作。')
            continue
        if checked.get('op', 'connect') == 'connect':
            if checked.get('from_node') not in nodes or not checked.get('from_socket'):
                issues.append(f'{target}：源节点或端口缺失。')
                checked.update(basis='unknown', state='unknown', op='unknown')
            elif software == 'blender':
                src, dst = nodes[checked['from_node']], nodes[target[0]]
                sc, dc = CONTRACTS.get(src['type']), CONTRACTS.get(dst['type'])
                unchecked = not version_supported or not sc or not dc
                invalid = False
                if not unchecked:
                    for contract, side, socket in ((sc, 'outputs', checked['from_socket']), (dc, 'inputs', target[1])):
                        if socket not in contract[side]:
                            if contract.get('partial'):
                                unchecked = True
                            else:
                                invalid = True
                    if not invalid and not unchecked:
                        st, dt = sc['outputs'][checked['from_socket']], dc['inputs'][target[1]]
                        invalid = (st == 'shader') != (dt == 'shader')
                if invalid:
                    issues.append(f'{checked["from_node"]}.{checked["from_socket"]} → {target[0]}.{target[1]}：端口不存在或类型不兼容，未采用。')
                    checked.update(basis='unknown', state='unknown', op='unknown')
                elif unchecked:
                    checked['interface_check'] = 'unknown'
                    issues.append(f'{target[0]}.{target[1]}：当前版本/节点接口未覆盖，需按画面核查。')
                else:
                    checked['interface_check'] = 'display-names-4.0'
        candidates.append(checked)
    latest = latest_observations(candidates, lambda x: (x['to_node'], x['to_socket']), issues)
    for link in latest:
        if (link['to_node'], link['to_socket']) in invalid_targets:
            issues.append(f'{link["to_node"]}.{link["to_socket"]}：有无效来源的变更，旧接线不自动恢复。')
            continue
        if link.get('op', 'connect') == 'disconnect':
            continue
        if link['state'] in ('unknown', 'earlier') or link.get('op') == 'unknown':
            result['unknowns'].append({**link, 'value': f'{link["to_node"]}.{link["to_socket"]}：最终接线待确认；' + link['value']})
        else:
            result['links'].append(link)
    # Flag disconnected graph fragments, not just syntactically valid port pairs.
    if software == 'blender' and nodes:
        reached = {n['id'] for n in nodes.values() if n['type'] == 'Material Output'}
        while True:
            expanded = reached | {x['from_node'] for x in result['links'] if x['to_node'] in reached}
            if expanded == reached:
                break
            reached = expanded
        for node in nodes.values():
            if node['id'] not in reached:
                issues.append(f'{node["id"]}：尚未确认通往 Material Output 的完整路径。')
    parent_candidates=[]
    invalid_children=set()
    for edge in raw.get('hierarchy', []):
        checked=accept(edge,'父子关系')
        if not checked:
            if isinstance(edge,dict) and isinstance(edge.get('child'),str):invalid_children.add(edge['child'])
            continue
        parent,child=checked.get('parent'),checked.get('child')
        if not isinstance(parent,str) or not isinstance(child,str) or parent not in nodes or child not in nodes or parent==child:
            issues.append('父子关系节点身份无效，未进入最终拓扑。')
            if isinstance(child,str):invalid_children.add(child)
            continue
        parent_candidates.append(checked)
    for checked in latest_observations(parent_candidates,lambda x:x['child'],issues):
        parent,child=checked['parent'],checked['child']
        if child in invalid_children:
            issues.append(f'{child}：有无效父子变更，不能恢复旧拓扑。')
            continue
        if checked['basis']=='unknown' or checked['state']!='final':
            result['unknowns'].append({**checked,'value':f'{parent} → {child} 父子关系待确认；'+checked['value']})
        else:result['hierarchy'].append(checked)
    for shot in raw.get('screenshots', []):
        ref = shot.get('evidence_id')
        if ref in evidence and 'path' in evidence[ref] and shot.get('purpose') in ('effect', 'graph', 'detail'):
            result['screenshots'].append({**shot, 'path': evidence[ref]['path'], 'time': evidence[ref]['time']})
        else:
            issues.append('关键截图引用无效。')
    if not any(x['purpose'] == 'effect' for x in result['screenshots']):
        issues.append('缺少最终效果截图。')
    if not any(x['purpose'] == 'graph' for x in result['screenshots']) and software == 'blender':
        issues.append('缺少最终完整节点图；不可假定已完整还原。')
    return result


def choose_frames(frames: list[dict], chapters: list[dict], limit: int = 8) -> list[dict]:
    """Few high-coverage candidates plus both ends. No request per extracted frame."""
    if not frames:
        return []
    frames = sorted(frames, key=lambda x: x['time'])
    refs = defaultdict(set)
    for c, chapter in enumerate(chapters):
        for s, step in enumerate(chapter['steps']):
            for ref in step['evidence_ids']:
                refs[ref].add((c, s))
    chosen, covered = [frames[-1]], set(refs[frames[-1]['id']])
    if frames[0]['id'] != frames[-1]['id'] and limit > 1:
        chosen.append(frames[0])
        covered |= refs[frames[0]['id']]
    while len(chosen) < min(limit, len(frames)):
        remaining = [x for x in frames if x not in chosen]
        best = max(remaining, key=lambda x: (len(refs[x['id']] - covered), x['time']))
        chosen.append(best)
        covered |= refs[best['id']]
    return sorted(chosen, key=lambda x: x['time'])


def render_handoff(job: Path, handoff: dict) -> Path:
    from .render import cell, safe
    evidence = evidence_index(job)

    def refs(item):
        result = []
        for ref in item.get('evidence_ids', []):
            row = evidence[ref]
            t = row.get('time', row.get('start', 0))
            target = row.get('path', f'evidence.md#{ref.lower()}')
            result.append(f'[{clock(t)} · {ref}]({target})')
        return ' · '.join(result) or '无直接依据'

    def label(item):
        text = LABELS[item['basis']]
        if item['state'] == 'earlier':
            text += '；此前读数，后续未确认'
        if item.get('interface_check') == 'unknown':
            text += '；接口未校验'
        return text

    def fact_line(item):
        return f'{safe(item["value"])}（{label(item)}；{refs(item)}）'

    lines = ['# 复现入口', '', '> 仅依据视频提炼，尚未执行软件复现；先读本页，细节按链接回查。', '',
             '## 1. 目标效果与环境', '', fact_line(handoff['goal']), '']
    from .execution import execution_guide, feedback_guide
    lines[4:4]=execution_guide()
    if handoff.get('generation_warning'):
        lines[2:2] = ['> **入口未完成**：' + safe(handoff['generation_warning']), '']
    lines += ['- ' + fact_line(x) for x in handoff['environment'] + handoff['resources']] + ['']
    lines += ['## 2. 关键截图', '']
    # Embed at most effect + graph; detail images stay one click away.
    seen = set()
    for shot in sorted(handoff['screenshots'], key=lambda x: ('effect', 'graph', 'detail').index(x['purpose'])):
        path = shot['path']
        lines += [f'- [{safe(shot.get("note", shot["purpose"]))}]({path}) · `{path}` · {clock(shot["time"])}']
        if shot['purpose'] in ('effect', 'graph') and shot['purpose'] not in seen:
            lines += ['', f'![{safe(shot.get("note", shot["purpose"]))}]({path})', '']
            seen.add(shot['purpose'])
    lines += ['', '## 3. 最终节点与关键参数', '', '| 节点 ID | 节点类型 | 关键设置 | 依据 | 确认程度 |', '|---|---|---|---|---|']
    for node in handoff['nodes']:
        settings = [x for x in node['settings'] if x['state'] != 'temporary']
        if not settings:
            lines.append(f'| {node["id"]} | {cell(node["type"])} | {cell(node["identity"]["value"])} | {refs(node["identity"])} | {label(node["identity"])} |')
        for item in settings:
            value = f'{item["name"]} = {item["value"]}'
            if item.get('unit'):
                value += f' [{item["unit"]}]'
            if item.get('representation'):
                r = item['representation']
                value += f'；{r["model"]}/{r["channel"]}，{r["range"]}，编码 {r["encoding"]}；原读数 {r["raw"]}'
            if item.get('note'):
                value += '；' + item['note']
            for field,title in (('address','完整路径'),('measurement','单位/基准/正方向'),('enum_label','枚举文字'),('value_kind','值类型'),('dependency','前提顺序')):
                if item.get(field):
                    value += '；'+title+'：'+fact_line(item[field])
            lines.append(f'| {node["id"]} | {cell(node["type"])} | {cell(value)} | {refs(item)} | {label(item)} |')
        if node.get('template'):
            template=node['template']
            lines.append(f'| {node["id"]} | {cell(node["type"])} | 模板来源：{cell(template["value"])} | {refs(template)} | {label(template)} |')
    lines += ['', '## 4. 最终连线', '', '| 源节点 ID.输出端口 → 目标节点 ID.输入端口 | 依据 | 确认程度 |', '|---|---|---|']
    for link in handoff['links']:
        value = f'{link["from_node"]}.{link["from_socket"]} → {link["to_node"]}.{link["to_socket"]}'
        lines.append(f'| {cell(value)} | {refs(link)} | {label(link)} |')
    if handoff.get('hierarchy'):
        lines += ['', '| 父节点 → 子节点 | 依据 | 确认程度 |', '|---|---|---|']
        lines += [f'| {cell(x["parent"])} → {cell(x["child"])} | {refs(x)} | {label(x)} |' for x in handoff['hierarchy']]
    lines += ['', '属性定位未列出时仅有界面显示读数，不是可直接写入的文件/API键；不能自行补路径或枚举。', '']
    for field,title in (('appearance','材质、贴图与UV'),('animation','动画与交付范围')):
        lines += ['**'+title+'**', '']
        lines += ['- '+fact_line(x) for x in handoff.get(field,[])] or ['- 尚无可靠提炼记录，不代表视频未涉及；若影响目标效果，需回查原图/视频。']
        lines += ['']
    lines += ['', '## 5. 最短复现步骤与待确认项', '']
    # Construction order is explicitly a proposal; its underlying facts keep their provenance.
    lines += ['建议施工顺序（不是作者逐字操作）：', '']
    lines += [f'{i}. {fact_line(x)}' for i, x in enumerate(handoff['steps'], 1)] + ['']
    pending = handoff['unknowns']
    lines += ['待确认：', '']
    lines += ['- ' + fact_line(x) for x in pending]
    lines += ['- ' + safe(x) for x in dict.fromkeys(handoff['issues'])]
    if not pending and not handoff['issues']:
        lines += ['- 暂无结构校验疑点；仍不代表视觉效果已复现。']
    footer = ['[原始转写与截图](evidence.md)']
    if (job/'checkpoints.md').exists():
        footer.insert(0,'[按章节查阶段图](checkpoints.md)')
    if (job / 'tutorial.md').exists():
        footer.insert(0, '[按需查看完整过程](tutorial.md)')
    lines += ['', ' · '.join(footer), '']
    lines += feedback_guide()
    from .util import write_text
    target = job / 'summary.md'
    write_text(target, '\n'.join(lines))
    return target
