"""Authenticated thin Web API. Video work belongs to the independent worker."""
from __future__ import annotations

import json
import ipaddress
import html
import hmac
import re
import secrets
import shutil
import threading
import time
import urllib.parse
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import check_password_hash
from . import __version__

from .download import validate_bilibili_url
from .export import DOCUMENTS
from .media import VIDEO_EXTENSIONS
from .web_config import Settings
from .web_queue import QueueFull, TaskQueue
from .web_users import Users, download_name


def safe_result_path(root: Path, relative: str):
    path=PurePosixPath(relative)
    if path.is_absolute() or '..' in path.parts or '\\' in relative:
        raise ValueError('无效文件路径。')
    resolved=(root/relative).resolve()
    if not resolved.is_relative_to(root.resolve()) or not resolved.is_file():
        raise ValueError('结果不存在。')
    return resolved


def rendered_markdown(text, id):
    import bleach
    import markdown

    class Rewrite(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=False)
            self.parts=[]

        def handle_starttag(self,tag,attrs):
            clean=[]
            for key,value in attrs:
                value=value or ''
                if key in ('href','src'):
                    p=urllib.parse.urlsplit(value)
                    if p.scheme in ('http','https') and tag=='a':
                        pass
                    elif not p.scheme and not p.netloc and not p.path and p.fragment:
                        pass
                    elif not p.scheme and not p.netloc and p.path:
                        relative=urllib.parse.unquote(p.path)
                        if relative.startswith('/') or '..' in PurePosixPath(relative).parts or '\\' in relative:
                            continue
                        if tag=='a' and relative in DOCUMENTS:
                            value=url_for('document',id=id,name=relative)
                        else:
                            value=url_for('asset',id=id,relative=relative)
                        if p.fragment:
                            value+='#'+urllib.parse.quote(p.fragment)
                    else:
                        continue
                clean.append(f'{key}="{html.escape(value,quote=True)}"')
            if tag=='img':
                clean += ['loading="lazy"','decoding="async"']
            self.parts.append('<'+tag+(' '+' '.join(clean) if clean else '')+'>')

        def handle_endtag(self,tag): self.parts.append(f'</{tag}>')
        def handle_data(self,data): self.parts.append(html.escape(data))
        def handle_entityref(self,name): self.parts.append(f'&{name};')
        def handle_charref(self,name): self.parts.append(f'&#{name};')

    tags={'p','br','hr','h1','h2','h3','h4','h5','h6','ul','ol','li','em','strong','code','pre',
          'blockquote','a','img','table','thead','tbody','tr','td','th'}
    raw=markdown.markdown(text,extensions=['tables','fenced_code'])
    cleaned=bleach.clean(raw,tags=tags,attributes={'a':['href','id'],'img':['src','alt'],'code':['class']},
                         protocols={'http','https'},strip=True)
    parser=Rewrite()
    parser.feed(cleaned)
    return ''.join(parser.parts)


def create_app(settings: Settings | None = None):
    settings=settings or Settings.from_env()
    if settings.session_hours<=0:
        raise ValueError('登录凭证有效期必须大于0小时。')
    queue=TaskQueue(settings.root,settings.max_pending,settings.per_owner,settings.daily_limit,settings.global_daily_limit)
    users=Users(settings.root)
    if settings.local_mode and settings.trust_proxy:
        raise ValueError('本地免登录模式不接受反向代理。')
    if not settings.local_mode and not settings.admin_hash and not (settings.allow_shared_password and settings.password_hash):
        with queue.connect() as db:
            if not db.execute('SELECT 1 FROM users WHERE enabled=1 LIMIT 1').fetchone():
                raise ValueError('请配置管理员口令或先导入用户代码。')
    key=settings.secret_key
    if not key:
        path=settings.root/'session.key'
        try:
            with path.open('x',encoding='utf-8') as f:
                f.write(secrets.token_hex(32))
        except FileExistsError:
            pass
        key=path.read_text(encoding='utf-8')
    app=Flask(__name__,template_folder='web_templates',static_folder='web_static',static_url_path='/static')
    app.config.update(SECRET_KEY=key,MAX_CONTENT_LENGTH=settings.upload_bytes,MAX_FORM_MEMORY_SIZE=16384,MAX_FORM_PARTS=10,
        SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Lax',SESSION_COOKIE_SECURE=settings.secure_cookie,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=settings.session_hours),SESSION_REFRESH_EACH_REQUEST=False)
    app.extensions['task_queue']=queue
    app.extensions['web_settings']=settings
    if settings.trust_proxy:
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app=ProxyFix(app.wsgi_app,x_for=1,x_proto=1)
    attempts,attempt_lock={},threading.Lock()

    def csrf():
        if 'csrf' not in session:
            session['csrf']=secrets.token_urlsafe(24)
        return session['csrf']

    @app.context_processor
    def context():
        return {'csrf_token':csrf,'admin':session.get('admin',False),'local_mode':settings.local_mode}

    @app.before_request
    def authenticate():
        public=request.endpoint in ('login','health','ready','static')
        if settings.local_mode:
            try:
                local_peer=ipaddress.ip_address(request.remote_addr or '').is_loopback
                local_host=urllib.parse.urlsplit('http://'+request.host).hostname in ('127.0.0.1','localhost','::1')
            except ValueError:
                local_peer=local_host=False
            if not local_peer or not local_host:abort(403)
            if session.get('owner')!='local-user' or not session.get('local_mode'):
                session.clear()
                session.update(owner='local-user',admin=True,user_label='本地用户',local_mode=True,permanent=True,csrf=secrets.token_urlsafe(24))
            if request.endpoint=='login':
                return redirect(url_for('index')) if request.method=='GET' else ('本地模式无需登录。',405)
        if not settings.local_mode and not public and session.get('owner'):
            logged_in=session.get('authenticated_at')
            if (not isinstance(logged_in,(int,float)) or isinstance(logged_in,bool)
                    or not 0<=time.time()-logged_in<settings.session_hours*3600):
                # Invalidate pre-migration cookies too; polling cannot renew a login.
                session.clear()
                if request.path.startswith('/api/'):abort(401)
                return redirect(url_for('login'))
        if not public and not session.get('owner'):
            if request.path.startswith('/api/'):
                abort(401)
            return redirect(url_for('login'))
        if not settings.local_mode and not public and session.get('owner') and not session.get('admin'):
            account=users.get(session.get('account_id',''))
            if not (account and account['enabled']) and not (settings.allow_shared_password and session.get('legacy')):
                session.clear()
                if request.path.startswith('/api/'):abort(401)
                return redirect(url_for('login'))
        if request.method in ('POST','PUT','DELETE'):
            received=request.headers.get('X-CSRF-Token','') or (request.form.get('csrf','') if request.endpoint=='login' else '')
            expected=session.get('csrf','')
            if not expected or not hmac.compare_digest(received,expected):
                if request.endpoint=='login':
                    session.clear()
                    return render_template('login.html',error='登录页面已过期，请重新输入完整用户代码。',
                                           session_hours=settings.session_hours),403
                abort(403)

    @app.after_request
    def headers(response):
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='same-origin'
        response.headers['Content-Security-Policy']="default-src 'self'; img-src 'self'; style-src 'self'; script-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        if request.endpoint!='static':
            response.headers['Cache-Control']='no-store'
        return response

    @app.errorhandler(401)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    @app.errorhandler(429)
    def errors(exc):
        return jsonify(error={401:'请先登录。',403:'没有权限或页面已过期，请刷新后重试。',
            404:'任务或结果不存在。',413:'文件超过服务器限制。',429:'请求过多，请稍后重试。'}[exc.code]),exc.code

    @app.route('/login',methods=['GET','POST'])
    def login():
        error=''
        if request.method=='POST':
            ip=request.remote_addr or 'unknown'
            now=time.monotonic()
            with attempt_lock:
                for address in list(attempts):
                    if now-attempts[address][0]>900:
                        del attempts[address]
                if len(attempts)>=1024 and ip not in attempts:
                    abort(429)
                start,count=attempts.get(ip,(now,0))
                if count>=5:
                    abort(429)
            password=request.form.get('password','')
            # Bound expensive password hashing and never echo the submitted value.
            is_admin=bool(settings.admin_hash and len(password)<=256 and check_password_hash(settings.admin_hash,password))
            account=users.authenticate(password) if not is_admin else None
            legacy=bool(settings.allow_shared_password and settings.password_hash and len(password)<=256 and check_password_hash(settings.password_hash,password)) if not account and not is_admin else False
            valid=is_admin or account or legacy
            if valid:
                owner=account['id'] if account else 'admin' if is_admin else session.get('owner') or secrets.token_hex(16)
                session.clear()
                session.update(owner=owner,account_id=account['id'] if account else '',user_label=account['label'] if account else '管理员' if is_admin else '旧会话',
                               legacy=legacy,admin=is_admin,csrf=secrets.token_urlsafe(24),permanent=True,authenticated_at=time.time())
                with attempt_lock:
                    attempts.pop(ip,None)
                return redirect(url_for('index'))
            with attempt_lock:
                attempts[ip]=(start,count+1)
            error='口令不正确。'
        return render_template('login.html',error=error,session_hours=settings.session_hours),401 if error else 200

    @app.post('/logout')
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get('/')
    def index():
        return render_template('index.html',max_mb=settings.upload_bytes//1024**2,max_minutes=settings.max_seconds//60,
                               allow_upload=settings.allow_upload,retention_hours=settings.retention_hours)

    def allowed(id):
        row=queue.get(id)
        if not row or (row['owner']!=session['owner'] and not session.get('admin')):
            abort(404)
        return row

    def options(data):
        software=data.get('software','blender')
        voice=data.get('voice',True)
        if software not in ('blender','speedtree','generic') or not isinstance(voice,bool):
            raise ValueError('软件类型或配音选项无效。')
        return {'software':software,'voice':voice}

    def failure(row):
        # Preserve the child's precise failure even if a parent process only saw an exit code.
        if row['state']=='failed':
            path=queue.task_dir(row['id'])/'failure.json'
            if path.is_file():
                try:
                    detail=json.loads(path.read_text(encoding='utf-8'))
                    return str(detail.get('error',row['error']))[:1000],str(detail.get('phase',row['phase']))
                except (ValueError,OSError):
                    pass
        return row['error'],row['phase']

    @app.get('/api/tasks')
    def tasks():
        rows=queue.rows()
        active=sorted((r for r in rows if r['state'] in ('queued','running')),key=lambda x:x['seq'])
        positions={r['id']:i for i,r in enumerate(active,1)}
        result=[]
        for row in rows:
            own=row['owner']==session['owner'] or session.get('admin')
            item={k:row[k] for k in ('id','state','phase','created','updated')}
            item.update(title=row['title'] if own else '其他人的任务',own=bool(own),position=positions.get(row['id']))
            if own:
                item['error'],item['phase']=failure(row)
            if session.get('admin'):
                item['user_label']=row['user_label'] or '旧会话'
                item['source_url']=json.loads(row['options']).get('url','')
            if own:
                item['outcome']=row['outcome']
                item['expires_at']=(row['finished_at'] or row['updated'])+settings.retention_hours*3600 if row['state'] in ('completed','failed','cancelled') else None
            result.append(item)
        return jsonify(tasks=result,paused=queue.setting('paused')=='1',worker_alive=worker_alive(),quota=queue.quota(session['owner']))

    @app.get('/api/tasks/<id>')
    def task(id):
        row=allowed(id)
        result={k:row[k] for k in ('id','title','state','phase','error','created','updated')}
        result['error'],result['phase']=failure(row)
        if session.get('admin'):
            result['user_label']=row['user_label'] or '旧会话'
            result.update({k:row[k] for k in ('usage_calls','usage_tokens','outcome','started_at','finished_at')})
        root=queue.task_dir(id)/'result'
        result['documents']=sorted(p.name for p in root.glob('*.md') if p.name in DOCUMENTS) if row['state']=='completed' else []
        return jsonify(result)

    @app.post('/api/tasks')
    def submit_url():
        try:
            data=request.get_json(silent=True) or {}
            if not isinstance(data,dict):
                raise ValueError('提交格式无效。')
            choice=options(data)
            url=validate_bilibili_url(data.get('url',''))
            reference=urllib.parse.urlsplit(url).path.rstrip('/').split('/')[-1]
            id=queue.reserve(session['owner'],f'B站 · {reference}（待读取标题）',dict(choice,kind='url',url=url))
            return jsonify(id=id,state='queued'),202
        except (ValueError,QueueFull) as exc:
            return jsonify(error=str(exc)),429 if isinstance(exc,QueueFull) else 400

    @app.post('/api/upload')
    def upload():
        if not settings.allow_upload:
            return jsonify(error='视频上传暂时关闭，请使用 B站视频链接。'),403
        id=None
        try:
            choice=options({'software':request.args.get('software','blender'),'voice':request.args.get('voice','true')=='true'})
            name=re.split(r'[/\\]',request.args.get('filename',''))[-1][:180]
            extension=Path(name).suffix.lower()
            if extension not in VIDEO_EXTENSIONS:
                raise ValueError('请选择支持的视频文件。')
            if not request.content_length or request.content_length>settings.upload_bytes:
                abort(413)
            if shutil.disk_usage(settings.root).free<request.content_length+settings.min_free_bytes:
                raise ValueError('服务器剩余空间不足，请联系管理员。')
            filename='source'+extension
            id=queue.reserve(session['owner'],name,dict(choice,kind='upload',filename=filename),uploading=True)
            root=queue.task_dir(id)/'input'
            root.mkdir()
            total=0
            with (root/filename).open('xb') as f:
                while chunk:=request.stream.read(64*1024):
                    total+=len(chunk)
                    if total>settings.upload_bytes:
                        abort(413)
                    f.write(chunk)
            if total!=request.content_length:
                raise ValueError('上传不完整，请重新提交。')
            queue.ready(id)
            return jsonify(id=id,state='queued'),202
        except (ValueError,QueueFull) as exc:
            if id:
                queue.update(id,state='failed',error='上传失败。')
            return jsonify(error=str(exc)),429 if isinstance(exc,QueueFull) else 400
        except Exception:
            if id:
                queue.update(id,state='failed',error='上传失败。')
            raise

    @app.post('/api/tasks/<id>/cancel')
    def cancel(id):
        allowed(id)
        queue.cancel(id)
        return jsonify(ok=True)

    @app.route('/api/admin/queue',methods=['GET','POST'])
    def admin_queue():
        if not session.get('admin'):
            abort(403)
        if request.method=='POST':
            value=(request.get_json(silent=True) or {}).get('paused')
            if not isinstance(value,bool):
                return jsonify(error='paused 必须为布尔值。'),400
            queue.setting('paused','1' if value else '0')
        return jsonify(paused=queue.setting('paused')=='1',max_pending=settings.max_pending,max_calls=settings.max_calls)

    @app.get('/api/admin/users')
    def user_list():
        if not session.get('admin'):abort(403)
        with queue.connect() as db:
            rows=[dict(r) for r in db.execute('SELECT id,label,enabled,daily_limit FROM users ORDER BY created')]
        for row in rows:row['quota']=queue.quota(row['id'])
        return jsonify(users=rows)

    @app.post('/api/admin/users/<id>')
    def user_update(id):
        if not session.get('admin'):abort(403)
        data=request.get_json(silent=True) or {}
        if not isinstance(data,dict):return jsonify(error='请求格式无效。'),400
        limit,enabled=data.get('daily_limit'),data.get('enabled')
        if (not isinstance(data,dict) or isinstance(limit,bool) or not isinstance(limit,int)
                or not 0<=limit<=1000 or not isinstance(enabled,bool)):
            return jsonify(error='每日额度须为0至1000的整数；0表示不限。'),400
        try:users.configure(id,limit,enabled)
        except ValueError as exc:return jsonify(error=str(exc)),400
        return jsonify(ok=True)

    @app.get('/api/admin/usage')
    def usage_history():
        if not session.get('admin'):abort(403)
        with queue.connect() as db:
            rows=[dict(r) for r in db.execute('SELECT id,user_label,title,state,outcome,created,started_at,finished_at,usage_calls,usage_tokens FROM tasks ORDER BY seq DESC LIMIT 100')]
        return jsonify(records=rows,note='token来自已保存的模型usage响应；缺失不代表免费或零消耗，金额以云控制台为准。')

    def result_file(id,relative):
        row=allowed(id)
        if row['state']!='completed' or time.time()>=(row['finished_at'] or row['updated'])+settings.retention_hours*3600:
            abort(404)
        try:
            return safe_result_path(queue.task_dir(id)/'result',relative)
        except ValueError:
            abort(404)

    @app.get('/api/tasks/<id>/files/<path:relative>')
    def asset(id,relative):
        path=result_file(id,relative)
        if path.suffix not in ('.md','.json','.txt','.webp'):
            abort(404)
        response=send_file(path,mimetype='image/webp' if path.suffix=='.webp' else 'text/plain; charset=utf-8')
        return response

    @app.get('/tasks/<id>/view/<name>')
    def document(id,name):
        if name not in DOCUMENTS:
            abort(404)
        path=result_file(id,name)
        return render_template('document.html',id=id,name=name,
            content=rendered_markdown(path.read_text(encoding='utf-8-sig'),id))

    @app.get('/api/tasks/<id>/download')
    def download(id):
        row=allowed(id)
        if row['state']!='completed' or time.time()>=(row['finished_at'] or row['updated'])+settings.retention_hours*3600:
            abort(404)
        path=queue.task_dir(id)/'result.zip'
        if not path.is_file():
            abort(404)
        return send_file(path,as_attachment=True,download_name=download_name(row),mimetype='application/zip')

    def worker_alive():
        heartbeat=float(queue.setting('heartbeat') or '0')
        return time.time()-heartbeat<30

    @app.get('/admin')
    def admin_panel():
        if not session.get('admin'):abort(403)
        return render_template('admin.html')

    storage_cache={'at':0,'value':{}}
    @app.get('/api/admin/overview')
    def admin_overview():
        if not session.get('admin'):abort(403)
        if time.time()-storage_cache['at']>60:
            sizes={}
            for name in ('download-cache','tasks'):
                folder=settings.root/name
                sizes[name]=sum(p.stat().st_size for p in folder.rglob('*') if p.is_file() and not p.is_symlink()) if folder.exists() else 0
            disk=shutil.disk_usage(settings.root)
            storage_cache.update(at=time.time(),value=dict(bytes=sizes,disk_free=disk.free,disk_total=disk.total,sampled_at=time.time()))
        from .api_audit import rows as audit_rows
        return jsonify(worker_alive=worker_alive(),paused=queue.setting('paused')=='1',storage=storage_cache['value'],calls=audit_rows(settings.root))

    @app.get('/healthz')
    def health():
        try:
            queue.setting('paused')
            return jsonify(status='ok',worker_alive=worker_alive(),version=__version__)
        except Exception:
            return jsonify(status='unavailable'),503

    @app.get('/readyz')
    def ready():
        alive=worker_alive()
        return jsonify(ready=alive),200 if alive else 503

    return app


def serve(host='127.0.0.1',port=8765,local_mode=False):
    if local_mode and host not in ('127.0.0.1','localhost','::1'):
        raise ValueError('本地免登录模式只能监听127.0.0.1、localhost或::1；公网/局域网请使用带认证的服务器模式。')
    from waitress import serve as run
    app=create_app(Settings.from_env(local_mode=local_mode))
    import tempfile
    private_temp=app.extensions['web_settings'].root/'tmp'
    private_temp.mkdir(exist_ok=True)
    tempfile.tempdir=str(private_temp)
    print(f'Web: http://{host}:{port} ; 独立 worker 需另行启动。',flush=True)
    if local_mode:print('本地免登录模式；仅允许本机访问。请用worker --local和同一--env-file启动处理进程。',flush=True)
    run(app,host=host,port=port,threads=4,connection_limit=32,channel_timeout=120,
        max_request_body_size=app.config['MAX_CONTENT_LENGTH'],inbuf_overflow=512*1024,
        clear_untrusted_proxy_headers=not app.extensions['web_settings'].trust_proxy)
