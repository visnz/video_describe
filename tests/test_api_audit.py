import unittest
import urllib.error
from unittest.mock import patch
from pathlib import Path
from test_core import temporary
from bili_describe.api_audit import record,rows
from bili_describe.providers import Cloud, ProviderError

class AuditTests(unittest.TestCase):
    def test_http_failures_and_retries_are_durable_without_response_body(self):
        with temporary() as folder:
            root=Path(folder);job=root/'tasks'/('b'*32)/'analysis'/'job'
            job.mkdir(parents=True)
            with patch('bili_describe.providers.require_key',return_value='synthetic-only'), patch('bili_describe.providers.time.sleep'), patch('bili_describe.providers.urllib.request.urlopen',side_effect=lambda *a,**k: (_ for _ in ()).throw(urllib.error.HTTPError('https://example.invalid',503,'synthetic',{},None))):
                with self.assertRaises(ProviderError):
                    Cloud(job)._request_one('/synthetic',{'model':'synthetic'},'analyze')
            calls=rows(root)
            self.assertEqual(len(calls),3)
            self.assertTrue(all(c['status']=='http_error' and c['http_status']==503 for c in calls))
            self.assertNotIn('synthetic-only',str(calls))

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
