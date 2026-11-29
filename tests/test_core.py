from __future__ import annotations

import copy
import io
import json
import os
import shutil
import uuid
from contextlib import contextmanager
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from bili_describe.pipeline import align_window_boundaries, compact_summary
from bili_describe.practice import validate_spec
from bili_describe.providers import Cloud, decode_sse, speech_rows, transcribe
from bili_describe.schema import validate_steps
from bili_describe.subtitles import parse_subtitles
from bili_describe.util import job_lock, write_json

TEST_TEMP = Path(__file__).resolve().parent.parent / 'runs' / 'test-temp'
TEST_TEMP.mkdir(parents=True, exist_ok=True)


@contextmanager
def temporary():
    # Python 3.13's Windows mode=0700 temporary dirs cannot be traversed by some sandbox tokens.
    # Use ordinary inherited permissions for disposable, synthetic test data only.
    folder = TEST_TEMP / uuid.uuid4().hex
    folder.mkdir()
    try:
        yield str(folder)
    finally:
        target = folder.resolve()
        if target.parent != TEST_TEMP.resolve():
            raise RuntimeError('Temporary test path escaped its workspace.')
        shutil.rmtree(target)


def response(payload, content_type='application/json'):
    raw = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
    result = io.BytesIO(raw)
    result.headers = {'Content-Type': content_type}
    return result


class SpeechAndCaptionTests(unittest.TestCase):
    def test_sse_revisions_and_global_word_offset(self):
        events = [
            {'output': {'text': '第一句。', 'sentence': {'sentence_id': 1, 'sentence_end': False, 'begin_time': 0, 'end_time': 500, 'text': '错误'}}},
            {'output': {'text': '第一句。', 'sentence': {'sentence_id': 1, 'sentence_end': True, 'begin_time': 0, 'end_time': 600, 'text': '第一句。', 'words': [{'begin_time': 0, 'end_time': 600, 'text': '第一句'}]}}},
            {'output': {'text': '第一句。第二句。', 'sentence': {'sentence_id': 2, 'sentence_end': True, 'begin_time': 700, 'end_time': 1500, 'text': '第二句。'}}}]
        sse = '\r\n\r\n'.join('event:result\r\ndata:' + json.dumps(x) for x in events)
        rows = speech_rows({'events': decode_sse(sse)}, 180, 3)
        self.assertEqual([x['text'] for x in rows], ['第一句。', '第二句。'])
        self.assertEqual(rows[0]['start'], 180)
        self.assertEqual(rows[0]['words'][0]['end_time'], 180600)

    def test_partial_sentence_timing_never_discards_full_text(self):
        payload = {'output': {'text': '第一句。第二句。', 'sentence': {
            'begin_time': 1000, 'end_time': 2000, 'text': '第二句。', 'sentence_end': True}}}
        rows = speech_rows(payload, 180, 3)
        self.assertEqual(rows[0]['text'], '第一句。第二句。')
        self.assertEqual(rows[0]['timing'], 'coarse-chunk')
        self.assertTrue(rows[0]['needs_review'])

    def test_cumulative_completed_events_use_final_word_alignment_once(self):
        first = [{'begin_time': 100, 'end_time': 800, 'text': '添加', 'punctuation': ''},
                 {'begin_time': 800, 'end_time': 1500, 'text': '立方体', 'punctuation': '。'}]
        last = first + [{'begin_time': 2000, 'end_time': 2800, 'text': '添加', 'punctuation': ''},
                        {'begin_time': 2800, 'end_time': 4000, 'text': '倒角', 'punctuation': '。'}]
        events = [
            {'output': {'text': '添加立方体。', 'sentence': {'sentence_id': 1, 'sentence_end': True,
                'begin_time': 100, 'end_time': 1500, 'text': '添加立方体。', 'words': first}}},
            {'output': {'text': '添加立方体。添加倒角。', 'sentence': {'sentence_id': 2, 'sentence_end': True,
                'begin_time': 100, 'end_time': 4000, 'text': '添加立方体。添加倒角。', 'words': last}}}]
        rows = speech_rows({'events': events}, 180, 5)
        self.assertEqual([x['text'] for x in rows], ['添加立方体。', '添加倒角。'])
        self.assertEqual(rows[1]['start'], 182)
        self.assertEqual(rows[1]['words'][0]['begin_time'], 182000)
        self.assertTrue(all(x['timing'] == 'word-aligned' for x in rows))

    def test_subtitle_formats_and_duration_mismatch(self):
        with temporary() as folder:
            root = Path(folder)
            srt = root / 'a.srt'
            srt.write_text('1\n00:00:00,000 --> 00:00:01,500\n第一行\n第二行\n\n2\n00:00:01,500 --> 00:00:03,000\n参数0.1\n', encoding='utf-8-sig')
            self.assertEqual(len(parse_subtitles(srt, 3)), 2)
            vtt = root / 'b.vtt'
            vtt.write_text('WEBVTT\n\n00:00.000 --> 00:01.000 align:start\n<b>立方体</b>\n', encoding='utf-8')
            self.assertEqual(parse_subtitles(vtt, 3)[0]['text'], '立方体')
            bjson = root / 'a.json'
            write_json(bjson, {'body': [{'from': 0, 'to': 2, 'content': '倒角'}]})
            self.assertEqual(parse_subtitles(bjson, 3)[0]['text'], '倒角')
            with self.assertRaises(ValueError):
                parse_subtitles(srt, 1)

    def test_changed_autodetected_caption_invalidates_transcript_cache(self):
        with temporary() as folder:
            root = Path(folder)
            video = root / 'lesson.mp4'
            captions = video.with_suffix('.srt')
            captions.write_text('1\n00:00:00,000 --> 00:00:01,000\n旧参数\n', encoding='utf-8')
            write_json(root / 'manifest.json', {'source_path': str(video), 'sha256': 'same-video', 'duration': 3, 'has_audio': True})
            first = transcribe(root, Cloud(root), provider='auto')
            captions.write_text('1\n00:00:00,000 --> 00:00:01,000\n新参数\n', encoding='utf-8')
            second = transcribe(root, Cloud(root), provider='auto')
            self.assertEqual(first[0]['text'], '旧参数')
            self.assertEqual(second[0]['text'], '新参数')


class CloudTests(unittest.TestCase):
    def test_qwen_structured_stages_and_handoff_budget(self):
        for model, stage, json_mode, budget in (
            ('qwen4-max', 'analyze', True, 12000),
            ('qwen4-max', 'refine', True, 12000),
            ('qwen4-max', 'handoff', True, 24000),
            ('qwen4-max', 'overview', False, 12000),
            ('other-model', 'handoff', False, 12000),
        ):
            with self.subTest(model=model, stage=stage), temporary() as folder:
                cloud = Cloud(Path(folder))
                with patch.object(cloud.policy, 'candidates', return_value=[model]), patch.object(cloud, '_request_one', return_value={}) as request:
                    cloud.request('/compatible-mode/v1/chat/completions', {
                        'model': model, 'messages': [{'role': 'user', 'content': 'Return JSON'}],
                        'max_tokens': 12000}, stage)
                payload = request.call_args.args[1]
                self.assertEqual(payload.get('response_format') == {'type': 'json_object'}, json_mode)
                self.assertEqual(payload['max_tokens'], budget)

    def test_cache_and_payload_change(self):
        with temporary() as folder, patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'test-secret', 'DASHSCOPE_HOST': 'https://example.test'}):
            cloud = Cloud(Path(folder), max_calls=2)
            with patch('urllib.request.urlopen', side_effect=lambda *a, **k: response({'ok': True})) as transport:
                cloud.request('/api/test', {'model': 'a'}, 'test')
                cloud.request('/api/test', {'model': 'a'}, 'test')
                cloud.request('/api/test', {'model': 'b'}, 'test')
            self.assertEqual(transport.call_count, 2)
            self.assertEqual(cloud.budget['hits'], 1)
            for path in Path(folder).rglob('*'):
                if path.is_file():
                    self.assertNotIn('test-secret', path.read_text(encoding='utf-8'))

    def test_auth_error_is_not_retried_or_body_logged(self):
        with temporary() as folder, patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'test-secret'}):
            error = urllib.error.HTTPError('https://example.test', 401, 'bad', {}, io.BytesIO(b'test-secret'))
            with patch('urllib.request.urlopen', side_effect=error) as transport:
                with self.assertRaises(RuntimeError) as caught:
                    Cloud(Path(folder)).request('/test', {}, 'auth')
            self.assertEqual(transport.call_count, 1)
            self.assertNotIn('test-secret', str(caught.exception))

    def test_rate_limit_retry_is_bounded_by_shared_budget(self):
        with temporary() as folder, patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'test-secret'}):
            error = urllib.error.HTTPError('https://example.test', 429, 'busy', {}, io.BytesIO())
            budget = {'calls': 0, 'hits': 0}
            with patch('urllib.request.urlopen', side_effect=error) as transport, patch('time.sleep'):
                with self.assertRaisesRegex(RuntimeError, 'max-calls'):
                    Cloud(Path(folder), max_calls=1, budget=budget).request('/test', {}, 'budget')
            self.assertEqual(transport.call_count, 1)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.step = {'title': '倒角', 'start': 0, 'end': 3, 'state': '物体模式', 'actions': ['添加倒角'],
                     'parameters': [{'name': 'Width', 'value': '0.1', 'source': 'T00001'}], 'connections': [],
                     'result': '边缘圆滑', 'evidence_ids': ['T00001'], 'status': 'observed', 'uncertainties': []}
        self.document = {'title': '测试', 'summary': '', 'software_version': '未知', 'steps': [self.step]}
        self.evidence = {'T00001': {'start': 0, 'end': 3}}

    def test_invented_parameter_source_is_rejected(self):
        self.step['parameters'][0]['source'] = 'F99999'
        with self.assertRaisesRegex(ValueError, '来源'):
            validate_steps(self.document, 0, 3, self.evidence)

    def test_out_of_window_and_nonfinite_times_rejected(self):
        for value in (4, float('nan'), float('inf')):
            with self.subTest(value=value):
                self.step['end'] = value
                with self.assertRaises(ValueError):
                    validate_steps(self.document, 0, 3, self.evidence)

    def test_multiple_real_source_ids_are_preserved(self):
        self.evidence['F0000000000'] = {'time': 1}
        self.step['parameters'][0]['source'] = 'T00001, F0000000000'
        validate_steps(self.document, 0, 3, self.evidence)
        self.assertEqual(self.step['parameters'][0]['sources'], ['T00001', 'F0000000000'])
        self.assertIn('F0000000000', self.step['evidence_ids'])

    def test_single_frame_point_preserves_step_without_inventing_duration(self):
        self.step.update(start=188, end=188, evidence_ids=['F0000188000'], parameters=[])
        self.evidence={'F0000188000': {'time': 188}}
        validate_steps(self.document, 180, 210, self.evidence)
        validate_steps(self.document, 180, 210, self.evidence)
        self.assertEqual((self.step['start'], self.step['end']), (188,188))
        self.assertEqual(self.step['time_kind'], 'point')
        self.assertEqual(self.step['status'], 'uncertain')
        self.assertEqual(len(self.step['uncertainties']), 1)
        from bili_describe.render import render_document
        with temporary() as folder:
            job=Path(folder)
            write_json(job/'manifest.json', {'source_name':'synthetic.mp4','duration':210,'frames':[]})
            write_json(job/'transcript.json', {'segments':[]})
            output=render_document(job,{'chapters':[self.document]},'detailed').read_text(encoding='utf-8')
            self.assertIn('单帧观察（操作起止未知）',output)
            self.assertNotIn('–00:03:08',output)

    def test_unbacked_point_reverse_and_outside_window_still_rejected(self):
        self.step['parameters']=[]
        self.step['evidence_ids']=['F0000188000']
        evidence={'F0000188000': {'time': 188}}
        for a,b in ((189,189),(210,210),(188,187)):
            self.step.update(start=a,end=b)
            with self.subTest(a=a,b=b), self.assertRaises(ValueError):
                validate_steps(self.document,180,200,evidence)

    def test_cross_window_sentence_is_clipped_without_losing_source_bounds(self):
        self.step['start'], self.step['end'] = 2, 4
        self.evidence['T00001'] = {'start': 2, 'end': 4}
        align_window_boundaries(self.document, 0, 3, self.evidence)
        validate_steps(self.document, 0, 3, self.evidence)
        self.assertEqual(self.step['end'], 3)
        self.assertEqual(self.step['source_time_range'], [2, 4])

    def test_real_source_annotation_is_preserved_but_unknown_ids_rejected(self):
        self.step['parameters'][0]['source'] = 'T00001（口述）'
        validate_steps(self.document, 0, 3, self.evidence)
        self.assertEqual(self.step['parameters'][0]['source'], 'T00001')
        self.assertEqual(self.step['parameters'][0]['source_note'], 'T00001（口述）')
        self.step['parameters'][0]['source'] = 'T00001（另见F99999）'
        with self.assertRaises(ValueError):
            validate_steps(self.document, 0, 3, self.evidence)

    def test_large_or_uncited_time_overflow_still_rejected(self):
        self.step['end'] = 50
        align_window_boundaries(self.document, 0, 3, self.evidence)
        with self.assertRaises(ValueError):
            validate_steps(self.document, 0, 3, self.evidence)

    def test_empty_actions_preserve_step_and_mark_unknown(self):
        for actions in ([], [' ', '']):
            with self.subTest(actions=actions):
                document = copy.deepcopy(self.document)
                step = document['steps'][0]
                step['actions'] = actions
                step['status'] = 'observed'
                evidence_ids = list(step['evidence_ids'])
                validate_steps(document, 0, 3, self.evidence)
                validate_steps(document, 0, 3, self.evidence)
                self.assertEqual(len(document['steps']), 1)
                self.assertEqual(step['actions'], actions)
                self.assertEqual(step['evidence_ids'], evidence_ids)
                self.assertEqual(step['status'], 'uncertain')
                self.assertEqual(len(step['uncertainties']), 1)

    def test_empty_actions_still_require_real_evidence(self):
        self.step['actions'] = []
        self.step['evidence_ids'] = ['F999999']
        with self.assertRaises(ValueError):
            validate_steps(self.document, 0, 3, self.evidence)

    def test_non_array_actions_remain_invalid(self):
        for actions in (None, '', [None]):
            with self.subTest(actions=actions):
                self.step['actions'] = actions
                with self.assertRaises(ValueError):
                    validate_steps(self.document, 0, 3, self.evidence)

    def test_compact_summary_preserves_chapters_and_detailed_input(self):
        self.step['actions'].append('设置段数')
        document = {'chapters': [copy.deepcopy(self.document), copy.deepcopy(self.document)]}
        summary = compact_summary(document)
        self.assertEqual(len(summary['chapters']), 2)
        self.assertEqual(len(summary['chapters'][0]['steps'][0]['actions']), 1)
        self.assertEqual(len(document['chapters'][0]['steps'][0]['actions']), 2)

    def test_job_lock_released_after_failure(self):
        with temporary() as folder:
            root = Path(folder)
            with self.assertRaisesRegex(RuntimeError, 'fail'):
                with job_lock(root):
                    raise RuntimeError('fail')
            self.assertFalse((root / '.running').exists())

    def test_practice_rejects_arbitrary_geometry_or_nonfinite_values(self):
        with self.assertRaises(ValueError):
            validate_spec({'objects': [{'kind': 'python_script'}]})
        with self.assertRaises(ValueError):
            validate_spec({'objects': [{'kind': 'cube', 'scale': [1, float('nan'), 1]}]})


if __name__ == '__main__':
    unittest.main()
