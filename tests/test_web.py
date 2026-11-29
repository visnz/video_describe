from __future__ import annotations

import importlib.util
import io
import json
import re
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

from bili_describe.download import validate_bilibili_url
from bili_describe.export import package_result
from bili_describe.util import read_json, write_json, write_text
from bili_describe.web_config import Settings
from bili_describe.web_queue import QueueFull,TaskQueue,worker_lock
from bili_describe.web_worker import Worker
from test_core import temporary

WEB=all(importlib.util.find_spec(x) for x in ('flask','markdown','bleach','waitress'))
if WEB:
    from werkzeug.security import generate_password_hash
    from bili_describe.web import create_app
    from bili_describe.web_runner import execute_job


class QueueTests(unittest.TestCase):
    def test_fifo_limits_pause_and_no_parallel_claim(self):
        with temporary() as folder:
            queue=TaskQueue(Path(folder),max_pending=2,per_owner=1)
            a=queue.reserve('a','first',{})
            with self.assertRaises(QueueFull):queue.reserve('a','too many',{})
            b=queue.reserve('b','second',{})
            with self.assertRaises(QueueFull):queue.reserve('c','full',{})
            queue.setting('paused','1')
            self.assertIsNone(queue.claim())
            queue.setting('paused','0')
            self.assertEqual(queue.claim()['id'],a)
            self.assertIsNone(queue.claim())
            queue.update(a,state='completed')
            self.assertEqual(queue.claim()['id'],b)

    def test_recover_does_not_requeue_billed_work(self):
        with temporary() as folder:
            queue=TaskQueue(Path(folder))
            id=queue.reserve('a','video',{})
            queue.claim()
            queue.recover()
            self.assertEqual(queue.get(id)['state'],'failed')
            self.assertIsNone(queue.claim())

    def test_worker_and_orphan_execution_locks(self):
        with temporary() as folder:
            root=Path(folder)
            with worker_lock(root):
                with self.assertRaises(RuntimeError):
                    with worker_lock(root):pass
            worker=Worker(Settings(root))
            id=worker.queue.reserve('a','video',{})
            with worker_lock(root,'execution.lock'):
                worker.run(once=True)
            self.assertEqual(worker.queue.get(id)['state'],'queued')

    def test_parallel_worker_calls_run_only_one_job(self):
        with temporary() as folder:
            root=Path(folder)
            entered,release=threading.Event(),threading.Event()
            def execute(id):
                entered.set()
                release.wait(3)
                (root/'tasks'/id/'result.zip').write_bytes(b'synthetic')
            worker=Worker(Settings(root),execute=execute)
            first=worker.queue.reserve('a','first',{})
            worker.queue.reserve('b','second',{})
            thread=threading.Thread(target=worker.run_one)
            thread.start()
            self.assertTrue(entered.wait(3))
            self.assertFalse(worker.run_one())
            release.set()
            thread.join(3)
            self.assertEqual(worker.queue.get(first)['state'],'completed')

    def test_single_bili_url_only(self):
        self.assertEqual(validate_bilibili_url('https://www.bilibili.com/video/BV1abc?p=2&share=anything'),
                         'https://www.bilibili.com/video/BV1abc?p=2')
        for url in ('http://bilibili.com/video/BV1abc','https://127.0.0.1/private','file:///etc/passwd',
                    'https://bilibili.com.evil/video/BV123','https://www.bilibili.com/playlist/1',
                    'https://user:pass@www.bilibili.com/video/BV1abc'):
            with self.assertRaises(ValueError):validate_bilibili_url(url)


@unittest.skipUnless(WEB,'Install .[web] to run Web integration tests')
class WebTests(unittest.TestCase):
    def setup_app(self,root,**kwargs):
        kwargs.setdefault('allow_upload',True)
        self.settings=Settings(root,allow_shared_password=True,password_hash=generate_password_hash('synthetic-friend-password',method='pbkdf2:sha256:1000'),
            admin_hash=generate_password_hash('synthetic-admin-password',method='pbkdf2:sha256:1000'),
            secret_key='synthetic-only-signing-key-for-tests',min_free_bytes=0,**kwargs)
        self.app=create_app(self.settings)
        self.app.config['TESTING']=True
        return self.app.test_client()

    def login(self,client,admin=False):
        page=client.get('/login')
        token=re.search(r'name="csrf-token" content="([^"]+)"',page.text)[1]
        response=client.post('/login',data={'csrf':token,'password':'synthetic-admin-password' if admin else 'synthetic-friend-password'})
        self.assertEqual(response.status_code,302)
        with client.session_transaction() as s:token=s['csrf']
        return {'X-CSRF-Token':token}

    def test_auth_csrf_owner_and_admin_pause(self):
        with temporary() as folder:
            client=self.setup_app(Path(folder))
            self.assertEqual(client.get('/api/tasks').status_code,401)
            headers=self.login(client)
            self.assertEqual(client.post('/api/tasks',json={}).status_code,403)
            result=client.post('/api/tasks',headers=headers,json={'url':'https://www.bilibili.com/video/BV1test','software':'speedtree','voice':False})
            self.assertEqual(result.status_code,202)
            id=result.json['id']
            other=self.app.test_client()
            other_headers=self.login(other)
            self.assertEqual(other.get('/api/tasks/'+id).status_code,404)
            self.assertEqual(other.post('/api/admin/queue',headers=other_headers,json={'paused':True}).status_code,403)
            admin=self.app.test_client()
            admin_headers=self.login(admin,admin=True)
            self.assertEqual(admin.post('/api/admin/queue',headers=admin_headers,json={'paused':True}).status_code,200)
            self.assertTrue(admin.get('/api/tasks').json['paused'])
            self.assertEqual(admin.get('/api/tasks/'+id).status_code,200)

    def test_upload_disabled_in_page_and_api(self):
        with temporary() as folder:
            client=self.setup_app(Path(folder),allow_upload=False)
            headers=self.login(client)
            page=client.get('/').text
            self.assertNotIn('id="upload-tab"',page)
            self.assertNotIn('id="video"',page)
            self.assertIn('data-allow-upload="0"',page)
            result=client.post('/api/upload?filename=video.mp4',data=b'synthetic',headers=headers)
            self.assertEqual(result.status_code,403)
            self.assertEqual(self.app.extensions['task_queue'].rows(),[])

    def test_submit_ip_ignores_spoofed_forwarded_header_and_admin_only(self):
        with temporary() as folder:
            client=self.setup_app(Path(folder))
            headers=self.login(client)
            response=client.post('/api/tasks',headers={**headers,'X-Forwarded-For':'203.0.113.99'},
                json={'url':'https://www.bilibili.com/video/BV1test'})
            id=response.json['id']
            queue=self.app.extensions['task_queue']
            self.assertEqual(queue.get(id)['submitted_ip'],'')
            queue.update(id,title='真实视频标题')
            ordinary=client.get('/api/tasks').json['tasks'][0]
            self.assertNotIn('submitted_ip',ordinary)
            admin=self.app.test_client()
            self.login(admin,admin=True)
            detail=admin.get('/api/tasks').json['tasks'][0]
            self.assertNotIn('submitted_ip',detail)
            self.assertIn('user_label',detail)
            self.assertEqual(detail['title'],'真实视频标题')
            self.assertIn('BV1test',detail['source_url'])

    def test_trusted_proxy_ip_and_old_tasks_unknown(self):
        with temporary() as folder:
            client=self.setup_app(Path(folder),trust_proxy=True)
            headers=self.login(client)
            r=client.post('/api/tasks',headers={**headers,'X-Forwarded-For':'203.0.113.42'},
                          json={'url':'https://www.bilibili.com/video/BV1test'})
            queue=self.app.extensions['task_queue']
            self.assertEqual(queue.get(r.json['id'])['submitted_ip'],'')
            old=queue.reserve('old','old video',{})
            admin=self.app.test_client()
            self.login(admin,admin=True)
            self.assertNotIn('submitted_ip',admin.get('/api/tasks/'+old).json)

    def test_child_error_and_phase_survive_generic_parent_failure(self):
        with temporary() as folder:
            client=self.setup_app(Path(folder))
            headers=self.login(client)
            r=client.post('/api/tasks',headers=headers,json={'url':'https://www.bilibili.com/video/BV1test'})
            id=r.json['id']
            queue=self.app.extensions['task_queue']
            queue.update(id,state='failed',phase='',error='generic failure')
            write_json(queue.task_dir(id)/'failure.json',{'error':'B站下载失败（HTTP 403）','phase':'downloading'})
            row=client.get('/api/tasks/'+id).json
            self.assertEqual(row['error'],'B站下载失败（HTTP 403）')
            self.assertEqual(row['phase'],'downloading')

    @unittest.skipUnless(importlib.util.find_spec('yt_dlp'),'yt-dlp not installed')
    def test_single_download_limit_is_success_not_failure(self):
        import yt_dlp
        from bili_describe.download import download_video
        with temporary() as folder:
            directory=Path(folder)/'input'
            captured=[]
            def complete_then_stop(info,download):
                (directory/'source.mp4').write_bytes(b'synthetic finished video')
                raise yt_dlp.utils.MaxDownloadsReached()
            with patch('yt_dlp.YoutubeDL') as cls:
                downloader=cls.return_value.__enter__.return_value
                downloader.extract_info.return_value={'title':'真实标题','duration':12}
                downloader.process_ie_result.side_effect=complete_then_stop
                result=download_video('https://www.bilibili.com/video/BV1test',directory,1024,60,on_metadata=captured.append)
            self.assertEqual(result.name,'source.mp4')
            self.assertEqual(captured[0]['title'],'真实标题')

    def test_upload_is_private_queued_and_size_limited(self):
        with temporary() as folder:
            client=self.setup_app(Path(folder),upload_bytes=100)
            headers=self.login(client)
            response=client.post('/api/upload?filename=..%2Fclip.mp4&software=generic&voice=false',data=b'synthetic-video',headers=headers)
            self.assertEqual(response.status_code,202)
            id=response.json['id']
            queue=self.app.extensions['task_queue']
            self.assertEqual(queue.get(id)['state'],'queued')
            self.assertTrue((queue.task_dir(id)/'input/source.mp4').exists())
            self.assertEqual(client.post('/api/upload?filename=clip.mp4',data=b'x'*101,headers=headers).status_code,413)
            self.assertEqual(client.get('/api/tasks/'+id+'/files/../input/source.mp4').status_code,404)
            self.assertEqual(client.get('/api/tasks/'+id+'/download').status_code,404)

    def test_health_and_login_rate_limit(self):
        with temporary() as folder:
            client=self.setup_app(Path(folder))
            self.assertEqual(client.get('/healthz').status_code,200)
            self.assertEqual(client.get('/readyz').status_code,503)
            queue=self.app.extensions['task_queue']
            queue.setting('heartbeat',time.time())
            self.assertEqual(client.get('/readyz').status_code,200)
            token=re.search(r'name="csrf-token" content="([^"]+)"',client.get('/login').text)[1]
            for _ in range(5):
                self.assertEqual(client.post('/login',data={'csrf':token,'password':'wrong'}).status_code,401)
            self.assertEqual(client.post('/login',data={'csrf':token,'password':'wrong'}).status_code,429)

    def test_synthetic_video_mock_cloud_upload_to_zip_and_private_browse(self):
        from bili_describe.demo import make_video
        with temporary() as folder:
            root=Path(folder)
            video=make_video(root/'synthetic')
            client=self.setup_app(root/'private')
            headers=self.login(client)
            response=client.post('/api/upload?filename=demo.mp4&software=generic&voice=true',headers=headers,data=video.read_bytes())
            self.assertEqual(response.status_code,202)
            id=response.json['id']
            queue=self.app.extensions['task_queue']
            # A synthetic sidecar gives immutable original speech evidence.
            captions=queue.task_dir(id)/'input/source.srt'
            captions.write_bytes(video.with_suffix('.srt').read_bytes())
            calls=[]
            def fake_chat(cloud,model,messages,label):
                calls.append(label)
                payload=json.loads(messages[1]['content'][0]['text'])
                if label=='handoff':
                    frame=payload['candidate_frames'][-1]
                    return json.dumps({'software_version':'synthetic','goal':{
                        'value':'合成立方体、倒角、粗糙度演示','basis':'visual','evidence_ids':[frame['id']],
                        'at':frame['time'],'state':'final'},'nodes':[],'links':[],
                        'screenshots':[{'evidence_id':frame['id'],'purpose':'effect','note':'合成测试结果'}],
                        'steps':[],'unknowns':[]})
                steps=[]
                for row in payload['transcript']:
                    steps.append({'title':row['text'],'start':row['start'],'end':row['end'],
                        'state':'合成状态','actions':[row['text']],'parameters':[],'connections':[],
                        'result':'合成结果','evidence_ids':[row['id'],payload['frames'][0]['id']],
                        'status':'uncertain','uncertainties':['合成测试未复刻']})
                return json.dumps({'title':'合成教程','summary':'保留全部三步','software_version':'synthetic','steps':steps})
            def execute(id):
                with patch('bili_describe.providers.Cloud.chat',new=fake_chat):
                    execute_job(queue,id,self.settings)
            worker=Worker(self.settings,execute=execute)
            self.assertTrue(worker.run_one())
            self.assertEqual(queue.get(id)['state'],'completed',queue.get(id)['error'])
            self.assertEqual(calls,['analyze','handoff'])
            result=queue.task_dir(id)/'result'
            transcript=read_json(result/'transcript.json')
            self.assertEqual(len(transcript['segments']),3)
            document=read_json(result/'detailed.json')
            self.assertEqual(sum(len(c['steps']) for c in document['chapters']),3)
            for name in ('summary.md','tutorial.md','evidence.md','checkpoints.md'):
                page=client.get(f'/tasks/{id}/view/{name}')
                self.assertEqual(page.status_code,200)
                self.assertNotIn('<script>alert',page.text)
            img=next((result/'frames').glob('*.webp')).name
            with client.get(f'/api/tasks/{id}/files/frames/{img}') as asset:
                self.assertEqual(asset.status_code,200)
                self.assertEqual(asset.mimetype,'image/webp')
            anonymous=self.app.test_client()
            self.assertEqual(anonymous.get(f'/api/tasks/{id}/files/frames/{img}').status_code,401)
            with client.get(f'/api/tasks/{id}/download') as download:
                archive=download.data
            with ZipFile(io.BytesIO(archive)) as z:
                self.assertTrue({'summary.md','tutorial.md','evidence.md','transcript.json'}<=set(z.namelist()))
                self.assertFalse(any(p.endswith(('.mp4','.mp3','.jpg')) or 'cache/' in p or p=='.env' for p in z.namelist()))
                self.assertIn('.webp',z.read('evidence.md').decode())

    def test_markdown_xss_external_images_and_path_escape_blocked(self):
        from bili_describe.web import rendered_markdown,safe_result_path
        with temporary() as folder:
            self.setup_app(Path(folder))
            with self.app.test_request_context('/'):
                output=rendered_markdown('<script>alert(1)</script> ![x](https://evil.example/pixel) [bad](javascript:alert(1)) [escape](../secret) ![local](frames/F1.webp)','a'*32)
            self.assertNotIn('<script',output)
            self.assertNotIn('src="https:',output)
            self.assertNotIn('javascript:',output)
            self.assertNotIn('href="../',output)
            self.assertIn('/files/frames/F1.webp',output)
            with self.assertRaises(ValueError):safe_result_path(Path(folder),'../outside')


if __name__=='__main__':unittest.main()
