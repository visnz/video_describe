from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from bili_describe.pipeline import run_video
from bili_describe.util import read_json, write_json
from test_core import temporary


class PipelineTests(unittest.TestCase):
    def test_multiple_windows_both_documents_and_resume(self):
        self.exercise('tutorial')

    def test_narrative_keeps_events_and_uses_its_own_documents(self):
        self.exercise('narrative')

    def exercise(self, profile):
        with temporary() as folder:
            root = Path(folder)
            video = root / 'lesson.mp4'
            video.write_bytes(b'synthetic test placeholder')
            captions = video.with_suffix('.srt')
            captions.write_text('1\n00:00:00,000 --> 00:00:15,000\n添加立方体\n\n'
                                '2\n00:00:15,000 --> 00:00:30,000\n添加倒角\n', encoding='utf-8')
            job = root / 'job'
            job.mkdir()
            frames = []
            for t in (0, 12, 15, 27):
                frame_id = f'F{t * 1000:010d}'
                path = f'frames/{frame_id}.jpg'
                (job / 'frames').mkdir(exist_ok=True)
                Image.new('RGB', (32, 32), 'blue').save(job / path)
                frames.append({'id': frame_id, 'time': t, 'path': path})
            write_json(job / 'manifest.json', {'format_version': 2, 'source_path': str(video),
                'source_name': video.name, 'sha256': 'test', 'duration': 30, 'has_audio': True, 'frames': frames})
            calls = []

            def fake_chat(_cloud, _model, messages, label):
                calls.append(label)
                if label == 'overview':
                    return '第一节添加立方体，第二节添加倒角。'
                if label == 'handoff':
                    return json.dumps({'software_version': 'unknown', 'goal': {
                        'value': '第一节添加立方体，第二节添加倒角。', 'basis': 'speech',
                        'evidence_ids': ['T00001', 'T00002'], 'at': 0, 'state': 'final'},
                        'nodes': [], 'links': [], 'environment': [], 'resources': [], 'steps': [],
                        'unknowns': [], 'screenshots': []})
                data = json.loads(messages[1]['content'][0]['text'])
                start, end = data['window_seconds']
                row, frame = data['transcript'][0], data['frames'][0]
                return json.dumps({'title': row['text'], 'summary': row['text'], 'software_version': '未知', 'people': ['甲：讲述者'],
                    'prerequisites': [], 'gaps': [], 'steps': [{'title': row['text'], 'start': start, 'end': end,
                        'state': '待核对', 'actions': [row['text']], 'parameters': [], 'connections': [],
                        'result': '检查结果', 'evidence_ids': [row['id'], frame['id']], 'status': 'uncertain',
                        'uncertainties': ['前置状态未知'], 'supplemental_actions': [],
                        'event_time': '视频未说明', 'claim_type': 'inference', 'important_details': [], 'relations': []}]})

            with patch('bili_describe.pipeline.prepare', return_value=job), patch('bili_describe.providers.Cloud.chat', new=fake_chat):
                run_video(video, root, mode='both', provider='captions', window=15, do_refine=False, profile=profile)
                first_calls = len(calls)
                run_video(video, root, mode='both', provider='captions', window=15, do_refine=False, profile=profile)
            self.assertEqual(first_calls, 3)
            # Structured analysis is reused; only the overview reaches the chat wrapper on rerun.
            self.assertEqual(len(calls), 4)
            prefix = 'narrative-' if profile == 'narrative' else ''
            document = read_json(job / f'{prefix}detailed.json')
            self.assertEqual(len(document['chapters']), 2)
            self.assertEqual(sum(len(c['steps']) for c in document['chapters']), 2)
            names = ('narrative-summary.md', 'narrative.md', 'evidence.md') if profile == 'narrative' else ('summary.md', 'tutorial.md', 'evidence.md')
            for name in names:
                text = (job / name).read_text(encoding='utf-8')
                self.assertIn('立方体', text)
                self.assertIn('倒角', text)
                if profile == 'narrative' and name != 'evidence.md':
                    self.assertIn('讲述者推测', text)
                    self.assertNotIn('Blender 版本', text)
            self.assertEqual(read_json(job / 'status.json')['state'], 'completed')


if __name__ == '__main__':
    unittest.main()
