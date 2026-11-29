"""Administrator operations; no shell execution or secret retrieval endpoints."""
import hashlib
import json
import secrets
import shutil
import threading
import time

from flask import abort,jsonify,request,session
from werkzeug.security import check_password_hash,generate_password_hash

from .api_audit import rows as api_rows
from .download_cache import DownloadCache
from .web_queue import worker_lock


def register_admin(app,queue,users,settings):
    with queue.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS admin_actions(id INTEGER PRIMARY KEY,created REAL,actor TEXT,action TEXT,target TEXT,detail TEXT)')
    cache={'at':0,'value':{}};lock=threading.Lock()

    def guard():
        if not session.get('admin'):abort(403)

    def audit(action,target='',detail=None):
        with queue.connect() as db:
            db.execute('INSERT INTO admin_actions(created,actor,action,target,detail) VALUES(?,?,?,?,?)',
                       (time.time(),session.get('owner',''),action,target,json.dumps(detail or {},ensure_ascii=False)))

    def body():
        data=request.get_json(silent=True)
        if not isinstance(data,dict):raise ValueError('请求必须为JSON对象。')
        return data

    def integer(value):
        if isinstance(value,bool) or not isinstance(value,int) or not 0<=value<=10000:raise ValueError('额度须为0至10000整数，0为不限。')
        return value

    def size(folder):
        result=0
        for p in folder.rglob('*'):
            try:
                if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(settings.root):result+=p.stat().st_size
            except OSError:pass
        return result

    def storage():
        with lock:
            if time.time()-cache['at']>=60:
                groups={'source_cache':size(settings.root/'download-cache'),'deliveries':0,'analysis':0,'task_other':0,'database':0}
                for p in (settings.root/'tasks').glob('*'):
                    if not p.is_dir() or p.is_symlink():continue
                    delivery=size(p/'result');analysis=size(p/'analysis')
                    try:delivery+=(p/'result.zip').stat().st_size
                    except OSError:pass
                    groups['deliveries']+=delivery;groups['analysis']+=analysis
                    groups['task_other']+=max(0,size(p)-delivery-analysis)
                for p in settings.root.glob('*.sqlite3*'):
                    if p.is_file() and not p.is_symlink():groups['database']+=p.stat().st_size
                disk=shutil.disk_usage(settings.root)
                cache.update(at=time.time(),value=dict(groups=groups,free=disk.free,total=disk.total,sampled_at=time.time(),low_space=disk.free<settings.min_free_bytes))
        return cache['value']

    @app.after_request
    def audit_legacy(response):
        if request.method=='POST' and response.status_code<300 and session.get('admin') and request.endpoint in ('user_update','admin_queue','cancel'):
            d=request.get_json(silent=True) or {}
            clean={k:d[k] for k in ('daily_limit','enabled','paused') if isinstance(d,dict) and k in d}
            audit(request.endpoint,(request.view_args or {}).get('id',''),clean)
        return response

    @app.get('/api/admin/dashboard')
    def dashboard():
        guard();tasks=queue.rows();now=time.time()
        for r in tasks:
            for k in ('options','submitted_ip','owner'):r.pop(k,None)
            r['elapsed']=max(0,(r['finished_at'] or now)-(r['started_at'] or r['created']))
            r['progress']=None
            if r['state']=='running':
                for p in queue.task_dir(r['id']).glob('analysis/*/progress.json'):
                    try:r['progress']=json.loads(p.read_text(encoding='utf-8'))
                    except (OSError,ValueError):pass
        with queue.connect() as db:
            people=[dict(r) for r in db.execute('SELECT id,label,enabled,daily_limit,rotated_at FROM users ORDER BY created')]
            actions=[dict(r) for r in db.execute('SELECT * FROM admin_actions ORDER BY id DESC LIMIT 100')]
        for u in people:u['quota']=queue.quota(u['id'])
        return jsonify(tasks=tasks,users=people,actions=actions,calls=api_rows(settings.root),storage=storage(),
                       paused=queue.setting('paused')=='1',submissions_paused=queue.setting('submissions_paused')=='1',
                       global_daily_limit=queue.quota('admin')['global_limit'],global_used=queue.quota('admin')['global_used'],worker_alive=now-float(queue.setting('heartbeat') or 0)<30,
                       local_mode=settings.local_mode)

    @app.post('/api/admin/control')
    def control():
        guard()
        try:
            d=body();limit=integer(d.get('global_daily_limit'))
            if not isinstance(d.get('paused'),bool) or not isinstance(d.get('submissions_paused'),bool):raise ValueError('暂停状态必须为布尔值。')
            with queue.connect() as db:
                for k,v in dict(global_daily_limit=limit,paused=int(d['paused']),submissions_paused=int(d['submissions_paused'])).items():
                    db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(k,str(v)))
            audit('control',detail=dict(global_daily_limit=limit,paused=d['paused'],submissions_paused=d['submissions_paused']));return jsonify(ok=True)
        except ValueError as e:return jsonify(error=str(e)),400

    @app.post('/api/admin/accounts')
    def create_account():
        guard()
        if settings.local_mode:abort(400)
        try:
            d=body();limit=integer(d.get('daily_limit'));name=d.get('name')
            if not isinstance(name,str):raise ValueError('请填写角色前缀。')
            row,code=users.generate([name],limit)[0];audit('create_user',row['id'],{'label':row['label'],'daily_limit':limit})
            return jsonify(id=row['id'],label=row['label'],code=code)
        except ValueError as e:return jsonify(error=str(e)),400

    @app.post('/api/admin/accounts/<id>')
    def manage_account(id):
        guard()
        if settings.local_mode:abort(400)
        try:
            d=body();u=users.get(id)
            if not u:abort(404)
            if d.get('action')=='reset':
                code=u['label'].rsplit('-',1)[0]+'-'+secrets.token_urlsafe(15)
                with queue.connect() as db:
                    db.execute('UPDATE users SET password_hash=?,code_digest=?,rotated_at=? WHERE id=?',
                               (generate_password_hash(code),hashlib.sha256(code.encode()).hexdigest(),time.time(),id))
                audit('reset_code',id);return jsonify(code=code,label=u['label'])
            limit=integer(d.get('daily_limit'))
            if not isinstance(d.get('enabled'),bool):raise ValueError('启停状态必须为布尔值。')
            users.configure(id,limit,d['enabled']);audit('update_user',id,dict(daily_limit=limit,enabled=d['enabled']))
            return jsonify(ok=True)
        except ValueError as e:return jsonify(error=str(e)),400

    @app.post('/api/admin/password')
    def password():
        guard()
        if settings.local_mode:abort(400)
        try:
            d=body();old=d.get('current','');new=d.get('new','')
            if not isinstance(old,str) or not isinstance(new,str) or not 12<=len(new)<=256 or len(old)>256:raise ValueError('新口令须为12至256字符。')
            if not check_password_hash(queue.setting('admin_password_hash') or settings.admin_hash,old):raise ValueError('当前管理员口令不正确。')
            with queue.connect() as db:
                for k,v in {'admin_password_hash':generate_password_hash(new),'admin_rotated_at':str(time.time())}.items():
                    db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(k,v))
            audit('change_admin_password');session.clear();return jsonify(ok=True,relogin=True)
        except ValueError as e:return jsonify(error=str(e)),400

    @app.post('/api/admin/tasks/<id>/action')
    def task_action(id):
        guard()
        try:
            d=body();r=queue.get(id)
            if not r:abort(404)
            if d.get('action')=='cancel':queue.cancel(id);audit('cancel',id)
            elif d.get('action')=='resume':
                if r['state'] not in ('failed','cancelled') or not queue.task_dir(id).is_dir():raise ValueError('仅可续跑仍有文件的失败/取消任务。')
                # Serialize restart with the worker and reject active siblings.
                with worker_lock(settings.root,'execution.lock'), worker_lock(settings.root,'cleanup.lock'):
                    with queue.connect() as db:
                        db.execute('BEGIN IMMEDIATE')
                        if db.execute("SELECT 1 FROM tasks WHERE state IN ('queued','running','uploading') AND owner=?",(r['owner'],)).fetchone():raise ValueError('该用户已有活跃任务。')
                        task_root=queue.task_dir(id)
                        if task_root.is_symlink() or task_root.resolve().parent != (settings.root/'tasks').resolve():raise ValueError('Unsafe task path')
                        # Preserve interrupted packaging without overwriting prior evidence.
                        suffix=secrets.token_hex(8)
                        for name in ('result','result.zip'):
                            source=task_root/name
                            if source.exists():
                                if source.is_symlink() or not source.resolve().is_relative_to(task_root.resolve()):raise ValueError('Unsafe result path')
                                source.rename(task_root/(name+'.previous-'+suffix))
                        db.execute("UPDATE tasks SET state='queued',phase='starting',error='',cancel_requested=0,finished_at=NULL,updated=? WHERE id=?",(time.time(),id))
                    (queue.task_dir(id)/'failure.json').unlink(missing_ok=True)
                audit('resume',id,{'may_bill':True})
            else:raise ValueError('未知操作。')
            return jsonify(ok=True)
        except (ValueError,RuntimeError) as e:return jsonify(error=str(e)),400

    @app.route('/api/admin/cleanup',methods=['GET','POST'])
    def cleanup():
        guard();now=time.time()
        with queue.connect() as db:
            expired=[dict(r) for r in db.execute("SELECT * FROM tasks WHERE (state IN ('completed','failed','cancelled') AND COALESCE(finished_at,updated)<?) OR (state='uploading' AND updated<?)",(now-settings.retention_hours*3600,now-3600))]
        preview=dict(tasks=len(expired),task_bytes=sum(size(queue.task_dir(r['id'])) for r in expired),note='仅清理已过期且未使用的任务/视频缓存，数据库及审计记录保留。')
        if request.method=='GET':return jsonify(preview)
        try:
            if body().get('confirm') is not True:raise ValueError('请先查看预览并确认清理。')
            with worker_lock(settings.root,'execution.lock'):
                if queue.cleanup(settings.retention_hours) is False:raise ValueError('另一个清理正在执行，请稍后再试。')
                DownloadCache(settings.root,settings.download_cache_hours).cleanup(queue)
            cache['at']=0;audit('cleanup_expired',detail=preview);return jsonify(ok=True,preview=preview)
        except (ValueError,RuntimeError) as e:return jsonify(error=str(e)),400
