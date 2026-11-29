import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from bili_describe.pipeline import refine


class RefinementRecoveryTests(unittest.TestCase):
    def chapter(self, count=1):
        return {'steps':[
            {'title':'Synthetic observation','start':i,'end':i+1,'state':'source state',
             'result':'source result','actions':['source action'],'evidence_ids':[f'F{i}'],
             'parameters':[],'connections':[],'status':'observed','uncertainties':[]}
            for i in range(count)],'gaps':[]}

    def run_refinement(self, chapter, responses):
        cloud=Mock()
        cloud.chat.side_effect=responses
        def frame(job,t):
            return {'id':f'F{int(t)}','time':t,'path':'synthetic.jpg'}
        with patch('bili_describe.pipeline.get_frame',side_effect=frame), patch('bili_describe.pipeline.visual_content',return_value=[]):
            return refine(Path('synthetic'),cloud,chapter,[],{},0,10)

    def test_bad_json_preserves_all_steps_and_marks_incomplete(self):
        original=self.chapter()
        result=self.run_refinement(copy.deepcopy(original),['{"updates": [broken'])
        self.assertEqual(len(result['steps']),len(original['steps']))
        self.assertEqual(result['steps'][0]['actions'],original['steps'][0]['actions'])
        self.assertEqual(result['steps'][0]['status'],'uncertain')
        self.assertTrue(result['gaps'])

    def test_invalid_patch_batch_does_not_mutate_valid_chapter(self):
        response={'updates':[{'step_index':0,'patch':{'actions':['wrong action'],'evidence_ids':['F999']}}]}
        result=self.run_refinement(self.chapter(),[json.dumps(response)])
        self.assertEqual(result['steps'][0]['actions'],['source action'])
        self.assertEqual(result['steps'][0]['evidence_ids'],['F0'])

    def test_later_patch_cannot_erase_incomplete_review_warning(self):
        response={'updates':[{'step_index':0,'patch':{'status':'observed','uncertainties':[]}}]}
        result=self.run_refinement(self.chapter(5),['broken',json.dumps(response)])
        self.assertEqual(len(result['steps']),5)
        self.assertTrue(all(step['status']=='uncertain' and step['uncertainties'] for step in result['steps']))

    def test_provider_failure_still_propagates(self):
        with self.assertRaises(RuntimeError):
            self.run_refinement(self.chapter(),[RuntimeError('provider unavailable')])
