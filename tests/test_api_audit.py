import unittest
from pathlib import Path
from test_core import temporary
from bili_describe.api_audit import record,rows

class AuditTests(unittest.TestCase):
    def test_request_lifecycle_and_task_retention(self):
        with temporary() as folder:
            root=Path(folder);job=root/'tasks'/('a'*32)/'analysis'/'job'
            id=record(job,'synthetic-model','analyze','started')
            record(job,'synthetic-model','analyze','success',{'total_tokens':12},call_id=id)
            result=rows(root)
            self.assertEqual(len(result),1)
            self.assertEqual(result[0]['status'],'success')
            self.assertEqual(result[0]['task_id'],'a'*32)
            self.assertNotIn('payload',result[0])
            self.assertNotIn('api_key',result[0])
