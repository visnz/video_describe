from __future__ import annotations

import importlib.util
import json
import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch,MagicMock

from bili_describe.web_config import Settings
from test_core import temporary

WEB=all(importlib.util.find_spec(x) for x in ('flask','markdown','bleach','waitress'))
if WEB:
    from bili_describe.web import create_app,serve
    from bili_describe.web_worker import Worker


@unittest.skipUnless(WEB,'Web extras required')
class LocalModeTests(unittest.TestCase):
    def test_no_user_code_required_and_mutations_still_require_csrf(self):
        with temporary() as folder:
            app=create_app(Settings(Path(folder),local_mode=True));c=app.test_client()
            page=c.get('/');self.assertEqual(page.status_code,200);self.assertIn('本地免登录',page.text)
            token=re.search(r'name="csrf-token" content="([^"]+)"',page.text)[1]
            self.assertEqual(c.get('/login').status_code,302)
            self.assertEqual(c.get('/api/tasks').status_code,200)
            self.assertEqual(c.post('/api/tasks',json={}).status_code,403)
            r=c.post('/api/tasks',headers={'X-CSRF-Token':token},json={'url':'https://www.bilibili.com/video/BV1synthetic'})
            self.assertEqual(r.status_code,202)
            self.assertEqual(app.extensions['task_queue'].get(r.json['id'])['owner'],'local-user')
            self.assertEqual(app.extensions['task_queue'].get(r.json['id'])['user_label'],'本地用户')
            self.assertEqual(c.get('/api/tasks').json['quota']['limit'],0)

    def test_remote_peers_forwarded_headers_and_rebinding_hosts_are_rejected(self):
        with temporary() as folder:
            c=create_app(Settings(Path(folder),local_mode=True)).test_client()
            self.assertEqual(c.get('/',environ_overrides={'REMOTE_ADDR':'192.168.1.10'},headers={'X-Forwarded-For':'127.0.0.1'}).status_code,403)
            self.assertEqual(c.get('/',base_url='http://example.test').status_code,403)
            self.assertEqual(c.get('/',base_url='http://127.0.0.1:8765').status_code,200)
            self.assertEqual(c.get('/',base_url='http://localhost:8765').status_code,200)

    def test_local_mode_rejects_public_bind_and_proxy_configuration(self):
        for host in ('0.0.0.0','192.168.1.2','example.test'):
            with self.assertRaisesRegex(ValueError,'本地免登录模式'):serve(host=host,local_mode=True)
        with temporary() as folder:
            with self.assertRaisesRegex(ValueError,'反向代理'):
                create_app(Settings(Path(folder),local_mode=True,trust_proxy=True))

    def test_local_settings_propagate_to_disposable_worker_child(self):
        with patch.dict(os.environ,{},clear=True):
            fresh=Settings.from_env(local_mode=True)
            self.assertEqual(fresh.root.name,'local-data')
            self.assertTrue(fresh.allow_upload)
            self.assertFalse(fresh.trust_proxy)
        with temporary() as folder,patch.dict(os.environ,{'WEB_DATA_DIR':str(folder),'BILI_DESCRIBE_LOCAL_MODE':'1'}):
            settings=Settings.from_env();self.assertTrue(settings.local_mode)
            self.assertFalse(Settings.from_env(local_mode=False).local_mode)
            worker=Worker(settings);id=worker.queue.reserve('local-user','synthetic',{})
            child=MagicMock();child.poll.return_value=0;child.returncode=0
            with patch('bili_describe.web_worker.subprocess.Popen',return_value=child) as popen:
                worker.subprocess_job(id)
            self.assertEqual(popen.call_args.kwargs['env']['BILI_DESCRIBE_LOCAL_MODE'],'1')
            self.assertEqual(settings.daily_limit,0);self.assertEqual(settings.global_daily_limit,0)

    def test_local_upload_synthetic_video_mock_cloud_to_readable_zip(self):
        from bili_describe.demo import make_video
        from bili_describe.web_runner import execute_job
        from zipfile import ZipFile
        with temporary() as folder:
            root=Path(folder);video=make_video(root/'synthetic')
            settings=Settings(root/'private',local_mode=True,allow_upload=True,min_free_bytes=0)
            app=create_app(settings);c=app.test_client();page=c.get('/')
            token=re.search(r'name="csrf-token" content="([^"]+)"',page.text)[1]
            r=c.post('/api/upload?filename=demo.mp4&software=generic&voice=true',headers={'X-CSRF-Token':token},data=video.read_bytes())
            self.assertEqual(r.status_code,202);id=r.json['id'];q=app.extensions['task_queue']
            (q.task_dir(id)/'input/source.srt').write_bytes(video.with_suffix('.srt').read_bytes())
            def chat(cloud,model,messages,label):
                p=json.loads(messages[1]['content'][0]['text'])
                if label=='handoff':
                    f=p['candidate_frames'][-1]
                    return json.dumps({'goal':{'value':'synthetic','basis':'visual','at':f['time'],'evidence_ids':[f['id']],'state':'final'},'nodes':[],'links':[]})
                a,b=p['window_seconds']
                return json.dumps({'steps':[{'title':'synthetic','state':'test','result':'synthetic shape visible','start':a,'end':b,'actions':['synthetic step'],
                    'evidence_ids':[p['frames'][0]['id']],'status':'uncertain','uncertainties':['synthetic only'],'parameters':[],'connections':[]}]})
            def execute(id):
                with patch('bili_describe.providers.Cloud.chat',new=chat):execute_job(q,id,settings)
            self.assertTrue(Worker(settings,execute=execute).run_one())
            self.assertEqual(q.get(id)['state'],'completed',q.get(id)['error'])
            for name in ('summary.md','tutorial.md','evidence.md','checkpoints.md'):
                self.assertEqual(c.get(f'/tasks/{id}/view/{name}').status_code,200)
            with c.get(f'/api/tasks/{id}/download') as response:self.assertEqual(response.status_code,200)
            with ZipFile(q.task_dir(id)/'result.zip') as z:self.assertIn('checkpoints.md',z.namelist())
