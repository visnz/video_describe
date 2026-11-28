from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from bili_describe.pipeline import analyze, run_video
from bili_describe.providers import Cloud, transcribe
from bili_describe.reproduction import build_handoff, check_fact, choose_frames
from bili_describe.util import read_json, write_json
from examples.ice_review import spec
from test_core import temporary


def fixture():
    raw = spec()
    # Only synthetic evidence metadata; no private screenshots or videos in tests.
    refs = set()
    def walk(value):
        if isinstance(value, dict):
            refs.update(value.get('evidence_ids', []))
            if 'evidence_id' in value:
                refs.add(value['evidence_id'])
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    walk(raw)
    evidence = {ref: {'id': ref, 'time': int(ref[1:])/1000, 'path': f'frames/{ref}.jpg'} for ref in refs}
    return raw, evidence


class ReproductionTests(unittest.TestCase):
    def test_silent_generic_multiwindow_analysis_and_handoff(self):
        from PIL import Image
        with temporary() as folder:
            job=Path(folder)
            frames=[]
            for t in range(0,30,3):
                ref=f'F{t*1000:010d}'
                (job/'frames').mkdir(exist_ok=True)
                Image.new('RGB',(32,32),'green').save(job/'frames'/f'{ref}.jpg')
                frames.append({'id':ref,'time':t,'path':f'frames/{ref}.jpg'})
            write_json(job/'manifest.json',{'duration':30,'sha256':'synthetic','frames':frames})
            calls=[]
            def chat(model,messages,label):
                calls.append((label,messages[0]['content']))
                payload=json.loads(messages[1]['content'][0]['text'])
                if label=='handoff':
                    f=payload['candidate_frames'][-1]
                    return json.dumps({'software_version':'SpeedTree 9.0','goal':{
                        'value':'生成花瓣','basis':'visual','evidence_ids':[f['id']],'at':f['time'],'state':'final'},
                        'nodes':[],'links':[],'environment':[],'resources':[],'steps':[],'unknowns':[],'screenshots':[]})
                a,b=payload['window_seconds']
                return json.dumps({'title':'花瓣','summary':'生成花瓣','steps':[{
                    'title':'调整花瓣','start':a,'end':b,'state':'生成器','actions':['调整花瓣'],
                    'parameters':[],'connections':[],'result':'花瓣可见','evidence_ids':[payload['frames'][0]['id']],
                    'status':'uncertain','uncertainties':['快速跳变参数未知']}]})
            cloud=Cloud(job)
            with patch.object(cloud,'chat',side_effect=chat):
                doc=analyze(job,cloud,[],'detailed',15,{'terms':[]},software='speedtree',frame_interval=3)
            self.assertEqual(len(doc['chapters']),2)
            self.assertEqual([x[0] for x in calls],['analyze','analyze','handoff'])
            self.assertIn('软件由 software 提供',calls[0][1])
            self.assertEqual(doc['reproduction']['software'],'speedtree')
            # A failed final overview must not discard paid-for full chapters.
            with patch.object(cloud,'chat',side_effect=ValueError('handoff 输出被截断')) as again:
                partial=analyze(job,cloud,[],'detailed',15,{'terms':[]},software='speedtree',frame_interval=3)
            self.assertEqual(again.call_count,1)  # Both analyzed windows came from cache.
            self.assertEqual(partial['chapters'],doc['chapters'])
            self.assertIn('入口未完成',partial['reproduction']['generation_warning'])
            self.assertEqual(partial['reproduction']['nodes'],[])
            self.assertFalse(partial['practice_verified'])
            from bili_describe.reproduction import render_handoff
            from bili_describe.export import package_result
            write_json(job/'transcript.json',{'segments':[]})
            (job/'tutorial.md').write_text('full original steps',encoding='utf-8')
            report=render_handoff(job,partial['reproduction']).read_text(encoding='utf-8')
            self.assertIn('**入口未完成**',report)
            self.assertIn('(tutorial.md)',report)
            self.assertTrue(package_result(job,job/'result').is_file())

    def test_ice_node_ownership_height_and_normal_chain(self):
        raw, evidence = fixture()
        result = build_handoff(raw, evidence)
        self.assertEqual(result['issues'], [])
        nodes = {n['id']: n for n in result['nodes']}
        values = lambda node: {s['name']:s['value'] for s in nodes[node]['settings']}
        self.assertEqual(values('mapping')['Scale'], '(1, 1, 1)')
        self.assertEqual(values('noise_roughness')['Scale'], '4.200')
        pairs = {(x['from_node'],x['from_socket'],x['to_node'],x['to_socket']) for x in result['links']}
        self.assertIn(('ramp_shape','Color','bump_shape','Height'), pairs)
        self.assertIn(('bump_shape','Normal','bump_detail','Normal'), pairs)
        self.assertIn(('bump_detail','Normal','bsdf','Normal'), pairs)
        self.assertNotIn(('bump_shape','Normal','bsdf','Normal'), pairs)
        self.assertFalse(result['verification']['blender_executed'])
        self.assertNotIn('Vector Math', {n['type'] for n in result['nodes']})

    def test_invalid_socket_and_mapping_scalar_are_quarantined(self):
        raw, evidence = fixture()
        raw['nodes'][1]['settings'][0]['value'] = '4.200'
        raw['links'].append({**raw['links'][-1], 'from_node':'mapping', 'from_socket':'Vector',
            'to_node':'bump_detail','to_socket':'Vector','value':'bad Vector input'})
        result = build_handoff(raw, evidence)
        mapping = next(n for n in result['nodes'] if n['id']=='mapping')
        self.assertEqual(mapping['settings'], [])
        self.assertTrue(any('端口不存在' in x for x in result['issues']))
        self.assertFalse(any(x['to_socket']=='Vector' and x['to_node']=='bump_detail' for x in result['links']))

    def test_valid_strength_connection_is_not_case_hardcoded_out(self):
        raw, evidence = fixture()
        raw['links'].append({**raw['links'][-1], 'from_node':'ramp_shape', 'from_socket':'Color',
            'to_node':'bump_detail','to_socket':'Strength','value':'another tutorial actually wires Strength'})
        result = build_handoff(raw, evidence)
        self.assertTrue(any(x['to_socket']=='Strength' for x in result['links']))

    def test_later_unknown_does_not_resurrect_older_setting(self):
        raw, evidence = fixture()
        setting = copy.deepcopy(raw['nodes'][1]['settings'][0])
        setting.update(at=300.13,evidence_ids=['F0000300130'],basis='unknown',state='unknown',value='later obscured')
        raw['nodes'][1]['settings'].append(setting)
        result = build_handoff(raw, evidence)
        self.assertEqual(result['nodes'][1]['settings'][0]['value'], 'later obscured')

    def test_disconnect_and_conflict_do_not_become_final_links(self):
        raw, evidence = fixture()
        link = copy.deepcopy(raw['links'][-1])
        link.update(op='disconnect', value='disconnected at end')
        raw['links'].append(link)
        result = build_handoff(raw, evidence)
        self.assertFalse(any(x['to_node']=='output' for x in result['links']))
        self.assertTrue(any('冲突' in x for x in result['issues']))

    def test_color_preserves_hsv_and_refuses_guessed_conversion(self):
        raw, evidence = fixture()
        color = raw['nodes'][5]['settings'][-1]
        result = check_fact(color, evidence)
        self.assertEqual(result['representation']['raw'], '0.236')
        self.assertEqual(result['representation']['model'], 'HSV')
        self.assertEqual(result['representation']['encoding'], 'unknown')
        color['converted_value']='RGB 200'
        with self.assertRaisesRegex(ValueError, '换算'):
            check_fact(color, evidence)
        color.pop('converted_value')
        color['value']='RGB: 200, 200, 200 (Value: 0.236)'
        with self.assertRaisesRegex(ValueError,'RGB'):
            check_fact(color,evidence)

    def test_visual_cannot_cite_speech_or_invent_time(self):
        raw, evidence = fixture()
        value = raw['goal']
        with self.assertRaises(ValueError):
            check_fact({**value,'evidence_ids':['T00001']}, {'T00001':{'text':'hello','start':0,'end':2}})
        with self.assertRaises(ValueError):
            check_fact({**value,'at':120}, evidence)

    def test_uncovered_versions_are_not_claimed_interface_verified(self):
        raw, evidence = fixture()
        raw['software_version']='Blender 5.3'
        result = build_handoff(raw,evidence)
        self.assertTrue(any(x.get('interface_check')=='unknown' for x in result['links']))

    def test_frame_selection_includes_end_and_limits_images(self):
        frames=[{'id':f'F{i}','time':i} for i in range(20)]
        chapters=[{'steps':[{'evidence_ids':['F3','F4']},{'evidence_ids':['F3']}]}]
        result=choose_frames(frames,chapters,4)
        self.assertEqual(len(result),4)
        self.assertTrue({'F0','F3','F19'} <= {x['id'] for x in result})

    def test_visual_mode_never_calls_asr_and_archives_transcript(self):
        with temporary() as folder:
            job=Path(folder)
            write_json(job/'manifest.json',{'source_path':'fake.mp4','sha256':'synthetic','has_audio':True,'duration':10})
            old={'key':'old','provider':'captions','segments':[{'text':'原话'}]}
            write_json(job/'transcript.json',old)
            with patch.object(Cloud,'request',side_effect=AssertionError('must not call ASR')):
                self.assertEqual(transcribe(job,Cloud(job),provider='visual'),[])
            saved=list((job/'transcripts').glob('*.json'))
            self.assertEqual(read_json(saved[0]),old)
            self.assertEqual(read_json(job/'transcript.json')['provider'],'visual')

    def test_generic_software_uses_visual_pipeline_without_blender_glossary(self):
        with temporary() as folder:
            job=Path(folder)
            write_json(job/'manifest.json',{'source_path':'fake.mp4','source_name':'silent.mp4',
                'sha256':'synthetic','has_audio':True,'duration':20,'frames':[]})
            document={'format_version':1,'overview':'生成花瓣','software':'speedtree','profile':'tutorial','chapters':[]}
            with patch('bili_describe.pipeline.prepare',return_value=job), \
                 patch('bili_describe.pipeline.analyze',return_value=document) as analysis, \
                 patch('bili_describe.pipeline.render_document'), \
                 patch('bili_describe.pipeline.glossary',side_effect=AssertionError('Blender glossary forbidden')):
                run_video(Path('fake.mp4'),job,provider='visual',software='speedtree')
            self.assertEqual(analysis.call_args.args[6], '')
            self.assertEqual(analysis.call_args.args[5], {'terms':[]})
            self.assertEqual(analysis.call_args.args[-1], 'speedtree')


if __name__=='__main__':
    unittest.main()
