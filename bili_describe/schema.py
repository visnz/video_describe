from __future__ import annotations

import math
import re


def strings(value, field: str, nonempty: bool = False) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ValueError(f'{field} 必须是字符串数组。')
    if nonempty and not any(x.strip() for x in value):
        raise ValueError(f'{field} 不能为空。')
    return value


def validate_steps(data: dict, start: float, end: float, evidence: dict, profile: str = 'tutorial') -> dict:
    if not isinstance(data.get('steps'), list):
        raise ValueError('模型输出缺少 steps 数组。')
    for field in ('title', 'summary', 'software_version'):
        if not isinstance(data.get(field, ''), str):
            raise ValueError(f'{field} 必须为文字。')
    strings(data.setdefault('prerequisites', []), 'prerequisites')
    strings(data.setdefault('gaps', []), 'gaps')
    strings(data.setdefault('people', []), 'people')
    for index, step in enumerate(data['steps'], 1):
        if not isinstance(step, dict):
            raise ValueError('step 必须为对象。')
        for field in ('title', 'state', 'result'):
            if not isinstance(step.get(field), str):
                raise ValueError(f'步骤缺少文字字段 {field}。')
        a, b = step.get('start'), step.get('end')
        if (isinstance(a, bool) or isinstance(b, bool) or not isinstance(a, (float, int))
                or not isinstance(b, (float, int)) or not math.isfinite(a) or not math.isfinite(b)
                or a < start - .01 or b > end + .01 or a < 0 or b < a):
            raise ValueError(f'步骤 {index} 时间 {a!r}–{b!r}s 无效；当前窗口 {start:g}–{end:g}s。')
        actions = strings(step.get('actions'), 'actions')
        if not any(action.strip() for action in actions):
            notes = strings(step.setdefault('uncertainties', []), 'uncertainties')
            note = '模型未提供操作描述；保留本步骤及来源，具体操作待回查原始证据。'
            if note not in notes:
                notes.append(note)
        ids = strings(step.get('evidence_ids'), 'evidence_ids', True)
        if any(x not in evidence for x in ids):
            raise ValueError('模型引用了不存在的证据 ID。')
        if a == b:
            # A still image proves a point observation, not the duration of an operation.
            # Keep the original timestamp and every step; never invent an end time.
            if not any('time' in evidence[x] and abs(evidence[x]['time']-a) <= .01 for x in ids):
                raise ValueError(f'步骤 {index} 的单帧时间 {a:g}s 没有对应截图依据。')
            step['time_kind'] = 'point'
            notes = strings(step.setdefault('uncertainties', []), 'uncertainties')
            note = '仅定位到单帧观察，完整操作的起止时间未知；请回查此时刻前后画面。'
            if note not in notes:
                notes.append(note)
        nearby = any((evidence[x].get('start', evidence[x].get('time', 0)) <= b + 15
                      and evidence[x].get('end', evidence[x].get('time', 0)) >= a - 15) for x in ids)
        if not nearby:
            raise ValueError('步骤证据与步骤时间不匹配。')
        if step.get('status') not in ('observed', 'inferred', 'uncertain'):
            raise ValueError('步骤 status 无效。')
        strings(step.setdefault('uncertainties', []), 'uncertainties')
        strings(step.setdefault('supplemental_actions', []), 'supplemental_actions')
        if step['supplemental_actions'] and step['status'] == 'observed':
            step['status'] = 'inferred'
        if step['uncertainties']:
            step['status'] = 'uncertain'
        if profile == 'narrative':
            if step.get('claim_type') not in ('narrator', 'quoted_material', 'inference', 'unclear'):
                raise ValueError('叙事记录缺少有效 claim_type。')
            if step['claim_type'] in ('inference', 'unclear'):
                step['status'] = 'uncertain' if step['claim_type'] == 'unclear' or step['uncertainties'] else 'inferred'
            if not isinstance(step.setdefault('event_time', '未说明'), str):
                raise ValueError('event_time 必须为文字。')
            strings(step.setdefault('important_details', []), 'important_details')
            strings(step.setdefault('relations', []), 'relations')
        for field, required in (('parameters', ('name', 'value', 'source')),
                                ('connections', ('from', 'to', 'source'))):
            if not isinstance(step.setdefault(field, []), list):
                raise ValueError(f'{field} 必须为数组。')
            for item in step[field]:
                if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in required):
                    raise ValueError(f'{field} 字段不完整。')
                # Models sometimes put several valid IDs in the source string. Canonicalize
                # only separators; never accept an invented ID or discard an unknown source.
                raw_source = item['source'].strip()
                mentioned = re.findall(r'[TF]\d+', raw_source)
                if any(s not in evidence for s in mentioned):
                    raise ValueError('参数或节点连接包含不存在的来源。')
                clean_source = re.sub(r'（[^）]*）|\([^)]*\)', '', raw_source).strip()
                sources = item.get('sources') or re.split(r'[,，;；\s/]+', clean_source)
                if not isinstance(sources, list) or not sources or any(s not in evidence for s in sources):
                    raise ValueError('参数或节点连接包含不存在的来源。')
                for source in sources:
                    if source not in ids:
                        ids.append(source)
                item['source'] = sources[0]
                if raw_source != clean_source:
                    item['source_note'] = raw_source
                if len(sources) > 1:
                    item['sources'] = list(dict.fromkeys(sources))
                if field == 'parameters':
                    for key in ('node_type','property_path','path_kind','unit','reference','positive_direction',
                                'enum_label','value_kind','depends_on','template_path','template_node_id','basis'):
                        if key in item and not isinstance(item[key],str):
                            item.pop(key)
                            note=f'{item["name"]}：附加字段 {key} 无有效文字，按未知处理，原读数保留。'
                            if note not in step['uncertainties']:step['uncertainties'].append(note)
                    if 'basis' in item:
                        basis=item['basis']
                        if basis not in ('visual','speech','unknown'):
                            item['basis']='unknown'
                            step['uncertainties'].append('参数确认类别无效，按未知处理。')
                        if basis=='visual' and not any('time' in evidence[s] for s in sources):
                            item['basis']='unknown'
                            step['uncertainties'].append('参数画面确认缺少截图依据，按未知处理。')
                        if basis=='speech' and not any('text' in evidence[s] for s in sources):
                            item['basis']='unknown'
                            step['uncertainties'].append('参数口述确认缺少字幕依据，按未知处理。')
                    if item.get('value_kind')=='enum' and item.get('enum_label','unknown') in ('','unknown','未知'):
                        note=f'{item["name"]}：枚举文字未确认，不能把数字序号直接当成可执行枚举。'
                        if note not in step['uncertainties']:step['uncertainties'].append(note)
        if step['uncertainties']:
            step['status']='uncertain'
    return data
