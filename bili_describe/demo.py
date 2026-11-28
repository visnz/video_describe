from __future__ import annotations

import copy
from pathlib import Path

from .media import get_frame, prepare
from .providers import Cloud, transcribe
from .render import render_document, render_evidence, render_notes
from .util import command, read_json, write_json, write_text


def make_video(folder: Path) -> Path:
    from PIL import Image, ImageDraw, ImageFont
    folder.mkdir(parents=True, exist_ok=True)
    font_path = Path('C:/Windows/Fonts/msyh.ttc')
    font = ImageFont.truetype(str(font_path), 24) if font_path.exists() else ImageFont.load_default()
    for n, label in enumerate(('1. Add cube', '2. Bevel: width 0.10 / segments 3', '3. Roughness: 0.45'), 1):
        image = Image.new('RGB', (960, 540), '#242731')
        draw = ImageDraw.Draw(image)
        draw.rectangle((40, 55, 650, 440), fill='#373b47')
        draw.polygon([(250, 180), (390, 145), (440, 260), (305, 305)], fill='#7db1df')
        draw.polygon([(305, 305), (440, 260), (440, 355), (305, 395)], fill='#406789')
        draw.polygon([(250, 180), (305, 305), (305, 395), (250, 270)], fill='#5e8cb3')
        draw.text((55, 15), 'SYNTHETIC TEST - not Blender footage', font=font, fill='white')
        draw.text((55, 475), label, font=font, fill='white')
        draw.text((680, 95), f'Stage {n}', font=font, fill='#88beeb')
        image.save(folder / f'scene{n:02}.png')
    video = folder / 'demo.mp4'
    command(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-framerate', '1/4',
             '-i', str(folder / 'scene%02d.png'), '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono',
             '-t', '12', '-r', '24', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(video)])
    write_text(video.with_suffix('.srt'),
        '1\n00:00:00,000 --> 00:00:04,000\n添加一个立方体，确认处于物体模式。\n\n'
        '2\n00:00:04,000 --> 00:00:08,000\n添加倒角修改器，宽度零点一米，段数三。\n\n'
        '3\n00:00:08,000 --> 00:00:12,000\n设置材质的粗糙度为零点四五。\n')
    return video


def run_demo(output: Path) -> Path:
    video = make_video(output / 'demo-input')
    job = prepare(video, output, interval=4)
    segments = transcribe(job, Cloud(job), provider='captions')
    steps = []
    for i, row in enumerate(segments):
        frame = get_frame(job, row['start'] + 1)
        params = [[], [{'name': 'Width', 'value': '0.10 m', 'source': row['id']},
                       {'name': 'Segments', 'value': '3', 'source': row['id']}],
                  [{'name': 'Roughness', 'value': '0.45', 'source': row['id']}]]
        steps.append({'title': ['添加立方体', '设置倒角', '设置材质粗糙度'][i],
            'start': row['start'], 'end': row['end'], 'state': '示例前置状态，非真实软件识别结果。',
            'actions': [row['text']], 'parameters': params[i], 'connections': [],
            'result': '对照示例画面检查对应设置。', 'evidence_ids': [row['id'], frame['id']],
            'status': 'uncertain', 'uncertainties': ['这是人工编写的测试步骤，尚未经过模型或 Blender 验证。']})
    document = {'format_version': 1, 'mode': 'detailed', 'demo': True,
        'overview': '用合成视频测试提取 MP3、读取字幕、截图、证据引用以及两档 Markdown 的生成。',
        'chapters': [{'title': '基础几何体测试', 'summary': '立方体、倒角与材质。',
                      'software_version': '未知（合成测试）', 'prerequisites': ['无需 API Key'],
                      'steps': steps, 'gaps': []}], 'practice_verified': False}
    manifest = read_json(job / 'manifest.json')
    manifest['synthetic'] = True
    write_json(job / 'manifest.json', manifest)
    render_evidence(job, segments, manifest)
    render_notes(job, segments, manifest)
    for mode in ('rough', 'detailed'):
        result = copy.deepcopy(document)
        result['mode'] = mode
        write_json(job / f'{mode}.json', result)
        render_document(job, result, mode)
    write_json(job / 'status.json', {'state': 'completed', 'demo': True, 'calls': 0})
    return job
