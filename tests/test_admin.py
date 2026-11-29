import importlib.util
import json
import re
import time
import unittest
from pathlib import Path

from test_core import temporary
from bili_describe.web_config import Settings
from bili_describe.web_queue import TaskQueue,QueueFull,worker_lock
from bili_describe.api_audit import record,rows

WEB=all(importlib.util.find_spec(x) for x in ('flask','markdown','bleach'))
if WEB:
    from bili_describe.web import create_app
    from bili_describe.web_users import Users
    from werkzeug.security import generate_password_hash


@unittest.skipUnless(WEB,'Web extras required')
class AdminTests(unittest.TestCase):
    def setup_app(self,root):
        settings=Settings(root,admin_hash=generate_password_hash('synthetic-admin-password',method='pbkdf2:sha256:1000'),min_free_bytes=0)
        app=create_app(settings);app.config['TESTING']=True
        return app,app.test_client()

    def login(self,c,code='synthetic-admin-password'):
        token=re.search(r'name="csrf-token" content="([^"]+)"',c.get('/login').text)[1]
        self.assertEqual(c.post('/login',data={'csrf':token,'password':code}).status_code,302)
        with c.session_transaction() as s:return {'X-CSRF-Token':s['csrf']}

    def test_dashboard_permissions_and_csrf(self):
        with temporary() as folder:
            root=Path(folder);app,c=self.setup_app(root)
            self.assertEqual(c.get('/api/admin/dashboard').status_code,401)
            h=self.login(c)
            self.assertEqual(c.get('/admin').status_code,200)
            self.assertEqual(c.get('/api/admin/dashboard').status_code,200)
            self.assertEqual(c.post('/api/admin/control',json={}).status_code,403)
            u,code=Users(root).generate(['synthetic'],2)[0]
            friend=app.test_client();self.login(friend,code)
            self.assertEqual(friend.get('/admin').status_code,403)
            self.assertEqual(friend.get('/api/admin/dashboard').status_code,403)

    def test_create_reset_revoke_session_and_no_secret_audit(self):
        with temporary() as folder:
            root=Path(folder);app,c=self.setup_app(root);h=self.login(c)
            r=c.post('/api/admin/accounts',headers=h,json={'name':'synthetic','daily_limit':5})
            self.assertEqual(r.status_code,200);id=r.json['id'];old=r.json['code']
            friend=app.test_client();self.login(friend,old)
            task=TaskQueue(root).reserve(id,'preserved',{});TaskQueue(root).cancel(task)
            reset=c.post('/api/admin/accounts/'+id,headers=h,json={'action':'reset'})
            self.assertEqual(reset.status_code,200);new=reset.json['code']
            self.assertIsNone(Users(root).authenticate(old));self.assertEqual(friend.get('/api/tasks').status_code,401)
            self.login(friend,new);self.assertEqual(friend.get('/api/tasks/'+task).status_code,200)
            d=c.get('/api/admin/dashboard').text
            self.assertNotIn(old,d);self.assertNotIn(new,d)
            self.assertNotIn('password_hash',d);self.assertNotIn('code_digest',d)

    def test_persistent_global_quota_and_submission_pause(self):
        with temporary() as folder:
            root=Path(folder);app,c=self.setup_app(root);h=self.login(c)
            d=dict(global_daily_limit=1,paused=False,submissions_paused=True)
            self.assertEqual(c.post('/api/admin/control',headers=h,json=d).status_code,200)
            q=TaskQueue(root)
            with self.assertRaises(QueueFull):q.reserve('a','blocked',{})
            d['submissions_paused']=False;c.post('/api/admin/control',headers=h,json=d)
            id=q.reserve('a','one',{});q.claim();q.update(id,state='completed')
            with self.assertRaises(QueueFull):TaskQueue(root).reserve('b','two',{})

    def test_password_rotation_overrides_bootstrap_and_kicks_old_admin(self):
        with temporary() as folder:
            root=Path(folder);app,c=self.setup_app(root);h=self.login(c)
            another=app.test_client();self.login(another)
            r=c.post('/api/admin/password',headers=h,json={'current':'synthetic-admin-password','new':'synthetic-new-admin-password'})
            self.assertEqual(r.status_code,200)
            self.assertEqual(another.get('/api/admin/dashboard').status_code,401)
            self.login(c,'synthetic-new-admin-password')
            self.assertEqual(c.get('/admin').status_code,200)
            token=re.search(r'name="csrf-token" content="([^"]+)"',another.get('/login').text)[1]
            self.assertEqual(another.post('/login',data={'csrf':token,'password':'synthetic-admin-password'}).status_code,401)

    def test_cleanup_preserves_audit_and_active_tasks(self):
        with temporary() as folder:
            root=Path(folder);app,c=self.setup_app(root);h=self.login(c);q=app.extensions['task_queue']
            old=q.reserve('a','old',{});q.update(old,state='completed')
            (q.task_dir(old)/'result.zip').write_bytes(b'synthetic')
            with q.connect() as db:db.execute('UPDATE tasks SET finished_at=? WHERE id=?',(time.time()-90000,old))
            record(q.task_dir(old)/'analysis/job','synthetic','analyze','success',{'total_tokens':3})
            self.assertEqual(c.get('/api/admin/cleanup').json['tasks'],1)
            with worker_lock(root,'execution.lock'):
                self.assertEqual(c.post('/api/admin/cleanup',headers=h,json={'confirm':True}).status_code,400)
            self.assertTrue(q.task_dir(old).exists())
            self.assertEqual(c.post('/api/admin/cleanup',headers=h,json={'confirm':True}).status_code,200)
            self.assertFalse(q.task_dir(old).exists());self.assertEqual(len(rows(root)),1)
            self.assertEqual(q.get(old)['outcome'],'completed')

    def test_resume_requires_admin_and_keeps_original_task_identity(self):
        with temporary() as folder:
            root=Path(folder);app,c=self.setup_app(root);h=self.login(c);q=app.extensions['task_queue']
            id=q.reserve('a','retry',{});q.update(id,state='failed')
            (q.task_dir(id)/'result').mkdir()
            (q.task_dir(id)/'result/summary.md').write_text('partial evidence')
            (q.task_dir(id)/'result.zip').write_bytes(b'partial')
            self.assertEqual(c.post('/api/admin/tasks/'+id+'/action',headers=h,json={'action':'resume'}).status_code,200)
            self.assertEqual(q.get(id)['state'],'queued')
            self.assertFalse((q.task_dir(id)/'result').exists())
            self.assertEqual(len(list(q.task_dir(id).glob('result.previous-*'))),1)
            self.assertEqual(next(q.task_dir(id).glob('result.previous-*')).joinpath('summary.md').read_text(),'partial evidence')
            self.assertEqual(c.post('/api/admin/tasks/'+id+'/action',headers=h,json={'action':'resume'}).status_code,400)

    def test_usage_whitelist_discards_unexpected_provider_fields(self):
        with temporary() as folder:
            root=Path(folder);record(root/'tasks'/('a'*32)/'analysis/job','m','a','success',{'total_tokens':4,'secret':'do-not-store','body':{'anything':'private'}})
            self.assertNotIn('do-not-store',json.dumps(rows(root)))
