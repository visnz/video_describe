from __future__ import annotations

import copy
import unittest
from pathlib import Path

from PIL import Image

from bili_describe.export import package_result
from bili_describe.reproduction import build_handoff,render_handoff
from bili_describe.render import render_document
from bili_describe.schema import validate_steps
from bili_describe.util import write_json
from test_core import temporary


def fact(value,ref='F0000010000',basis='visual',state='final'):
    return dict(value=value,evidence_ids=[ref],basis=basis,state=state,at=10)


class ExecutionTests(unittest.TestCase):
    def evidence(self):
        return {'F0000010000':{'id':'F0000010000','time':10,'path':'frames/F0000010000.jpg'}}

    def raw(self):
        return dict(goal=fact('synthetic appearance'),software_version='synthetic',nodes=[
            dict(id='a',type='Branch',identity=fact('synthetic parent'),settings=[]),
            dict(id='b',type='Frond',identity=fact('synthetic child'),settings=[])],links=[])

    def test_full_paths_keep_spaces_and_do_not_merge_same_short_names(self):
        raw=self.raw()
        for path in ('Shape:Fold','Other:Fold','Segments:Length: + Relative'):
            raw['nodes'][0]['settings'].append(dict(fact('0.406'),name='Fold',address=dict(fact(path),kind='file_key')))
        result=build_handoff(raw,self.evidence(),'generic')
        self.assertEqual([s['address']['value'] for s in result['nodes'][0]['settings']],['Shape:Fold','Other:Fold','Segments:Length: + Relative'])

    def test_unproven_angle_semantics_is_quarantined_without_changing_value(self):
        raw=self.raw();reading=dict(fact('0.131'),name='Start angle')
        reading['measurement']=dict(fact('radians from downward'),evidence_ids=['F9999999999'])
        raw['nodes'][0]['settings']=[reading]
        result=build_handoff(raw,self.evidence(),'speedtree');p=result['nodes'][0]['settings'][0]
        self.assertEqual(p['value'],'0.131')
        self.assertEqual(p['measurement']['basis'],'unknown')
        self.assertNotIn('radians',p['measurement']['value'])

    def test_inferred_hierarchy_never_enters_confirmed_topology(self):
        raw=self.raw();raw['hierarchy']=[dict(fact('blocked edge',basis='unknown'),parent='a',child='b')]
        result=build_handoff(raw,self.evidence(),'speedtree')
        self.assertEqual(result['hierarchy'],[])
        self.assertTrue(any('a → b' in x['value'] for x in result['unknowns']))
        raw['hierarchy'][0]=dict(fact('visible synthetic edge'),parent='a',child='b')
        self.assertEqual(len(build_handoff(raw,self.evidence(),'speedtree')['hierarchy']),1)
        later=dict(fact('later blocked edge',basis='unknown'),parent='a',child='b',at=11,evidence_ids=['F0000011000'])
        raw['hierarchy'].append(later)
        evidence=self.evidence()|{'F0000011000':{'id':'F0000011000','time':11,'path':'frames/F0000011000.jpg'}}
        self.assertEqual(build_handoff(raw,evidence,'speedtree')['hierarchy'],[])
        raw['hierarchy'][-1]['parent']='unidentified_parent'
        self.assertEqual(build_handoff(raw,evidence,'speedtree')['hierarchy'],[])

    def test_unknown_numeric_enum_is_not_promoted_to_executable_name(self):
        step=dict(title='synthetic',state='unknown',result='shape visible',start=8,end=11,actions=['synthetic change'],
            evidence_ids=['F0000010000'],status='observed',parameters=[dict(name='Mode',value='3',source='F0000010000',value_kind='enum')])
        doc={'steps':[step]};validate_steps(doc,0,15,self.evidence())
        self.assertEqual(step['status'],'uncertain')
        self.assertNotIn('enum_label',step['parameters'][0])
        self.assertEqual(step['parameters'][0]['value'],'3')

    def test_invalid_optional_metadata_retains_original_reading(self):
        p=dict(name='Fold',value='0.406',source='F0000010000',property_path=None,unit={'guess':'radians'})
        step=dict(title='synthetic',state='unknown',result='visible',start=8,end=11,actions=['synthetic'],
                  evidence_ids=['F0000010000'],status='observed',parameters=[p])
        validate_steps({'steps':[step]},0,15,self.evidence())
        self.assertEqual(p['value'],'0.406');self.assertNotIn('unit',p)
        self.assertNotIn('property_path',p);self.assertEqual(step['status'],'uncertain')

    def test_render_old_data_adds_visual_method_text_feedback_and_phase_index(self):
        from zipfile import ZipFile
        with temporary() as folder:
            job=Path(folder);(job/'frames').mkdir();Image.new('RGB',(32,32),'green').save(job/'frames/F0000010000.jpg')
            manifest=dict(source_name='synthetic.mp4',duration=15,frames=list(self.evidence().values()))
            write_json(job/'manifest.json',manifest);write_json(job/'transcript.json',{'segments':[]})
            step=dict(title='synthetic shape',state='unknown',result='synthetic shape visible',start=0,end=8,
                actions=['synthetic change'],parameters=[dict(name='Fold',value='0.406',source='F0000010000')],
                connections=[],evidence_ids=['F0000010000'],status='uncertain',uncertainties=[])
            original=copy.deepcopy(step)
            doc=dict(software='generic',chapters=[dict(title='synthetic stage',steps=[step])],reproduction=build_handoff(self.raw(),self.evidence(),'generic'))
            render_document(job,doc,'detailed');render_document(job,doc,'rough')
            summary=(job/'summary.md').read_text(encoding='utf-8')
            self.assertLess(summary.index('复刻 Agent 先读'),summary.index('## 1.'))
            self.assertLess(summary.index('先确定教程重点与复刻范围'),summary.index('以已确认范围内的外观'))
            self.assertIn('允许多目标和分阶段重点',summary)
            self.assertIn('范围不清先问用户取舍',summary)
            self.assertIn('不能省掉必要',summary)
            self.assertIn('范围/取舍',summary)
            self.assertIn('外观和制作进度',summary);self.assertIn('默认纯文字',summary)
            self.assertIn('图片可选',summary);self.assertIn('未做视觉核对',summary)
            self.assertIn('checkpoints.md',summary);self.assertEqual(step,original)
            checkpoints=(job/'checkpoints.md').read_text(encoding='utf-8')
            self.assertIn('00:00:10',checkpoints);self.assertIn('邻近引用图',checkpoints)
            detail=(job/'tutorial.md').read_text(encoding='utf-8')
            self.assertIn('未知；仅有显示名',detail);self.assertNotIn('Shape:Fold',detail)
            archive=package_result(job,job/'result')
            with ZipFile(archive) as z:
                self.assertIn('checkpoints.md',z.namelist())
                self.assertIn('.webp',z.read('checkpoints.md').decode())

    def test_template_appearance_and_animation_keep_provenance_in_entry(self):
        raw=self.raw();raw['nodes'][0]['template']=fact('unknown path/id',basis='unknown')
        raw['appearance']=[fact('missing external texture',basis='unknown')]
        raw['animation']=[fact('extra growth goal not demonstrated',basis='unknown')]
        result=build_handoff(raw,self.evidence(),'generic')
        with temporary() as folder:
            job=Path(folder);write_json(job/'manifest.json',{'frames':list(self.evidence().values())});write_json(job/'transcript.json',{'segments':[]})
            report=render_handoff(job,result).read_text(encoding='utf-8')
            for text in ('missing external texture','extra growth goal not demonstrated','unknown path/id'):
                self.assertIn(text,report)
            self.assertFalse(result['verification']['blender_executed'])
