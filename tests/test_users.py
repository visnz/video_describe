from __future__ import annotations

import importlib.util
import json
import re
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from bili_describe.web_config import Settings
from bili_describe.web_queue import QueueFull, TaskQueue
from test_core import temporary

WEB=all(importlib.util.find_spec(x) for x in ('flask','werkzeug','markdown','bleach'))
if WEB:
    from bili_describe.web import create_app
    from bili_describe.web_users import Users,download_name
    from werkzeug.security import generate_password_hash


@unittest.skipUnless(WEB,'Web extras required')
class UserTests(unittest.TestCase):
    def test_stale_login_form_returns_fresh_form_instead_of_json(self):
        with temporary() as folder:
            root=Path(folder);u,code=Users(root).generate(['安比'],2)[0]
            app=create_app(Settings(root));c=app.test_client()
            c.get('/login')
            page=c.post('/login',data={'csrf':'stale-token','password':code})
            self.assertEqual(page.status_code,403)
            self.assertEqual(page.mimetype,'text/html')
            self.assertIn('登录页面已过期',page.text)
            token=re.search(r'name="csrf-token" content="([^"]+)"',page.text)[1]
            self.assertEqual(c.post('/login',data={'csrf':token,'password':code}).status_code,302)

    def test_login_expires_after_48_hours_without_polling_renewal(self):
        with temporary() as folder:
            root=Path(folder);u,code=Users(root).generate(['安比'],2)[0]
            app=create_app(Settings(root));c=app.test_client();self.login(c,code)
            self.assertEqual(app.config['PERMANENT_SESSION_LIFETIME'].total_seconds(),48*3600)
            self.assertFalse(app.config['SESSION_REFRESH_EACH_REQUEST'])
            old=time.time()-47*3600
            with c.session_transaction() as s:s['authenticated_at']=old
            self.assertEqual(c.get('/api/tasks').status_code,200)
            with c.session_transaction() as s:self.assertEqual(s['authenticated_at'],old)
            with c.session_transaction() as s:s['authenticated_at']=time.time()-48*3600
            self.assertEqual(c.get('/api/tasks').status_code,401)
            self.assertTrue(c.get('/').location.endswith('/login'))
            self.login(c,code)
            self.assertEqual(c.get('/api/tasks').status_code,200)
            with c.session_transaction() as s:self.assertEqual(s['owner'],u['id'])

    def test_pre_upgrade_admin_cookie_requires_reauthentication(self):
        with temporary() as folder:
            root=Path(folder);Users(root).generate(['妮可'],2)
            app=create_app(Settings(root));c=app.test_client()
            with c.session_transaction() as s:s.update(owner='old-admin',admin=True,permanent=True)
            self.assertEqual(c.get('/api/admin/users').status_code,401)
            self.assertEqual(c.get('/healthz').status_code,200)

    def login(self, client, code):
        token=re.search(r'name="csrf-token" content="([^"]+)"',client.get('/login').text)[1]
        response=client.post('/login',data={'csrf':token,'password':code})
        self.assertEqual(response.status_code,302)
        with client.session_transaction() as s:return {'X-CSRF-Token':s['csrf']}

    def test_persistent_identity_revocation_and_no_secret_exposure(self):
        with temporary() as folder:
            root=Path(folder);users=Users(root);(user,code),=users.generate(['安比'],2)
            self.assertRegex(code,r'^安比-[A-Za-z0-9_-]{20}$')
            self.assertNotIn(code,(root/'queue.sqlite3').read_bytes().decode('utf-8',errors='ignore'))
            app=create_app(Settings(root));one=app.test_client();two=app.test_client()
            h=self.login(one,code);self.login(two,code)
            r=one.post('/api/tasks',headers=h,json={'url':'https://www.bilibili.com/video/BV1synthetic'})
            self.assertEqual(r.status_code,202)
            self.assertEqual(two.get('/api/tasks/'+r.json['id']).status_code,200)
            self.assertNotIn(code,two.get('/api/tasks').text)
            self.assertNotIn('submitted_ip',two.get('/api/tasks').text)
            users.configure(user['id'],enabled=False)
            self.assertEqual(two.get('/api/tasks').status_code,401)

    def test_daily_budget_reservations_failure_no_refund_and_midnight(self):
        with temporary() as folder:
            root=Path(folder);u=Users(root).generate(['妮可'],2)[0][0];q=TaskQueue(root)
            a=q.reserve(u['id'],'first',{});q.cancel(a)
            self.assertEqual(q.quota(u['id'])['used'],0)
            for n in range(2):
                id=q.reserve(u['id'],'charged',{})
                with self.assertRaises(QueueFull):q.reserve(u['id'],'second active',{})
                q.claim();q.update(id,state='failed')
            with self.assertRaises(QueueFull):q.reserve(u['id'],'over budget',{})
            with patch('bili_describe.web_queue.time.time',return_value=time.time()+86400):
                self.assertEqual(q.quota(u['id'])['used'],0)
                self.assertTrue(q.reserve(u['id'],'next day',{}))

    def test_unlimited_personal_code_still_has_global_cap(self):
        with temporary() as folder:
            root=Path(folder);u=Users(root).generate(['比利'],0)[0][0];q=TaskQueue(root,global_daily_limit=1)
            a=q.reserve(u['id'],'one',{});q.claim();q.update(a,state='completed')
            with self.assertRaisesRegex(QueueFull,'网站今日'):q.reserve(u['id'],'two',{})

    def test_expiry_keeps_audit_title_outcome_usage_and_deletes_files(self):
        with temporary() as folder:
            root=Path(folder);q=TaskQueue(root);id=q.reserve('a','retained title',{'kind':'url','url':'https://www.bilibili.com/video/BV1synthetic'})
            q.claim();q.update(id,state='completed')
            private=q.task_dir(id);(private/'result.zip').write_bytes(b'synthetic')
            job=private/'analysis'/'synthetic';job.mkdir(parents=True)
            (job/'usage.jsonl').write_text(json.dumps({'usage':{'total_tokens':123}})+'\n',encoding='utf-8')
            with patch('bili_describe.web_queue.time.time',return_value=time.time()+86401):q.cleanup()
            row=q.get(id)
            self.assertFalse(private.exists());self.assertEqual(row['title'],'retained title')
            self.assertEqual((row['state'],row['outcome'],row['usage_calls'],row['usage_tokens']),('expired','completed',1,123))

    def test_expired_download_blocked_even_without_worker_cleanup_and_safe_name(self):
        with temporary() as folder:
            root=Path(folder);u,code=Users(root).generate(['可琳'],5)[0]
            app=create_app(Settings(root));client=app.test_client();self.login(client,code)
            q=app.extensions['task_queue'];id=q.reserve(u['id'],'视频:/unsafe?',{});q.update(id,state='completed')
            (q.task_dir(id)/'result.zip').write_bytes(b'synthetic')
            with client.get('/api/tasks/'+id+'/download') as r:
                self.assertEqual(r.status_code,200)
                self.assertNotIn(code,r.headers['Content-Disposition'])
                self.assertIn(id[:8],r.headers['Content-Disposition'])
            name=download_name(q.get(id));self.assertIn(u['label'],name);self.assertNotIn('/',name)
            with q.connect() as db:
                db.execute('UPDATE tasks SET finished_at=? WHERE id=?',(time.time()-86401,id))
            self.assertEqual(client.get('/api/tasks/'+id+'/download').status_code,404)

    def test_admin_edits_limits_and_legacy_password_disabled_by_default(self):
        with temporary() as folder:
            root=Path(folder);u,code=Users(root).generate(['猫又'],2)[0]
            app=create_app(Settings(root,password_hash=generate_password_hash('old-member'),admin_hash=generate_password_hash('synthetic-admin')))
            c=app.test_client();h=self.login(c,'synthetic-admin')
            self.assertEqual(c.get('/api/admin/users').status_code,200)
            self.assertEqual(c.post('/api/admin/users/'+u['id'],json={'daily_limit':5,'enabled':True},headers=h).status_code,200)
            self.assertEqual(Users(root).get(u['id'])['daily_limit'],5)
            friend=app.test_client();self.login(friend,code)
            self.assertEqual(friend.get('/api/admin/usage').status_code,403)
            x=app.test_client();token=re.search(r'name="csrf-token" content="([^"]+)"',x.get('/login').text)[1]
            self.assertEqual(x.post('/login',data={'csrf':token,'password':'old-member'}).status_code,401)

    def test_private_export_import_preserves_disabled_user(self):
        with temporary() as a,temporary() as b:
            first=Users(Path(a));u,code=first.generate(['安比'],5)[0]
            second=Users(Path(b));second.import_rows([u]);self.assertEqual(second.authenticate(code)['id'],u['id'])
            second.configure(u['id'],enabled=False);second.import_rows([u])
            self.assertIsNone(second.authenticate(code))


if __name__=='__main__':unittest.main()
