"""Small persistent FIFO; only the lock-holding worker may execute jobs."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from pathlib import Path

TERMINAL = ('completed', 'failed', 'cancelled', 'expired')


class QueueFull(ValueError):
    pass


class TaskQueue:
    def __init__(self, root: Path, max_pending=10, per_owner=1, daily_limit=0, global_daily_limit=0):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / 'queue.sqlite3'
        self.max_pending, self.per_owner = max_pending, per_owner
        self.daily_limit, self.global_daily_limit = daily_limit, global_daily_limit
        with self.connect() as db:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS tasks (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                owner TEXT NOT NULL, title TEXT NOT NULL, state TEXT NOT NULL,
                phase TEXT NOT NULL DEFAULT '', options TEXT NOT NULL,
                created REAL NOT NULL, updated REAL NOT NULL, error TEXT NOT NULL DEFAULT '',
                cancel_requested INTEGER NOT NULL DEFAULT 0);
              CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, label TEXT UNIQUE NOT NULL, code_digest TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
                daily_limit INTEGER NOT NULL DEFAULT 2, created REAL NOT NULL);
            ''')
            user_columns={r['name'] for r in db.execute('PRAGMA table_info(users)')}
            if 'rotated_at' not in user_columns:db.execute('ALTER TABLE users ADD COLUMN rotated_at REAL NOT NULL DEFAULT 0')
            columns={row['name'] for row in db.execute('PRAGMA table_info(tasks)')}
            if 'submitted_ip' not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN submitted_ip TEXT NOT NULL DEFAULT ''")
            for name, kind in {'user_label':"TEXT NOT NULL DEFAULT ''", 'started_at':'REAL',
                               'finished_at':'REAL', 'outcome':"TEXT NOT NULL DEFAULT ''",
                               'usage_calls':'INTEGER NOT NULL DEFAULT 0', 'usage_tokens':'INTEGER NOT NULL DEFAULT 0'}.items():
                if name not in columns:
                    db.execute(f'ALTER TABLE tasks ADD COLUMN {name} {kind}')

    @staticmethod
    def day_start(now=None):
        local=datetime.fromtimestamp(now if now is not None else time.time(),timezone(timedelta(hours=8)))
        return local.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()

    def quota(self, owner, db=None):
        if db is None:
            with self.connect() as connection:
                return self.quota(owner,connection)
        account=db.execute('SELECT * FROM users WHERE id=?',(owner,)).fetchone()
        limit=account['daily_limit'] if account else self.daily_limit
        configured=db.execute("SELECT value FROM settings WHERE key='global_daily_limit'").fetchone()
        global_limit=int(configured['value']) if configured else self.global_daily_limit
        cutoff=self.day_start()
        used=db.execute('SELECT COUNT(*) FROM tasks WHERE owner=? AND started_at>=?',(owner,cutoff)).fetchone()[0]
        reserved=db.execute("SELECT COUNT(*) FROM tasks WHERE owner=? AND state IN ('queued','uploading') AND started_at IS NULL",(owner,)).fetchone()[0]
        total=db.execute('SELECT COUNT(*) FROM tasks WHERE started_at>=?',(cutoff,)).fetchone()[0]
        held=db.execute("SELECT COUNT(*) FROM tasks WHERE state IN ('queued','uploading') AND started_at IS NULL").fetchone()[0]
        return dict(limit=limit,used=used,reserved=reserved,global_limit=global_limit,
                    global_used=total,global_reserved=held,timezone='UTC+08:00',enabled=bool(account['enabled']) if account else True)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=15000')
        try:
            with db:
                yield db
        finally:
            db.close()

    def task_dir(self, id: str) -> Path:
        if not re.fullmatch(r'[a-f0-9]{32}', id):
            raise ValueError('任务 ID 无效。')
        path = self.root / 'tasks' / id
        if not path.resolve().is_relative_to(self.root):
            raise ValueError('任务路径不安全。')
        return path

    def reserve(self, owner, title, options, uploading=False, submitted_ip=''):
        now, id = time.time(), uuid.uuid4().hex
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            held=db.execute("SELECT value FROM settings WHERE key='submissions_paused'").fetchone()
            if held and held[0]=='1':raise QueueFull('管理员已暂停新提交。')
            quota=self.quota(owner,db)
            if not quota['enabled']:
                raise QueueFull('此用户代码已停用。')
            if quota['limit'] and quota['used']+quota['reserved']>=quota['limit']:
                raise QueueFull('今日额度已用完或被排队任务预留，次日北京时间00:00恢复。')
            if quota['global_limit'] and quota['global_used']+quota['global_reserved']>=quota['global_limit']:
                raise QueueFull('网站今日处理额度已满，请明天再来。')
            active = db.execute("SELECT owner FROM tasks WHERE state IN ('uploading','queued','running')").fetchall()
            if len(active) >= self.max_pending or sum(x['owner'] == owner for x in active) >= self.per_owner:
                raise QueueFull('队列已满，请等当前任务完成后再提交。')
            self.task_dir(id).mkdir(parents=True,exist_ok=True)
            user=db.execute('SELECT label FROM users WHERE id=?',(owner,)).fetchone()
            db.execute('INSERT INTO tasks(id,owner,title,state,options,created,updated,submitted_ip,user_label) VALUES(?,?,?,?,?,?,?,?,?)',
                       (id, owner, title[:180], 'uploading' if uploading else 'queued', json.dumps(options), now, now,'',user['label'] if user else '本地用户' if owner=='local-user' else '旧会话-'+owner[:6]))
        return id

    def get(self, id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM tasks WHERE id=?', (id,)).fetchone()
        return dict(row) if row else None

    def rows(self):
        with self.connect() as db:
            return [dict(x) for x in db.execute('SELECT * FROM tasks ORDER BY seq DESC LIMIT 100')]

    def update(self, id, **fields):
        if set(fields) - {'state','phase','error','cancel_requested','title','usage_calls','usage_tokens'}:
            raise ValueError('不允许修改该任务字段。')
        fields['updated'] = time.time()
        if fields.get('state') in ('completed','failed','cancelled'):
            fields.update(finished_at=time.time(),outcome=fields['state'])
        with self.connect() as db:
            db.execute('UPDATE tasks SET ' + ','.join(f'{k}=?' for k in fields) + ' WHERE id=?', [*fields.values(), id])

    def ready(self, id):
        with self.connect() as db:
            db.execute("UPDATE tasks SET state='queued', updated=? WHERE id=? AND state='uploading'", (time.time(),id))

    def begin_execution(self, id):
        # Also guards a fresh runner launched by an older still-running worker.
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM tasks WHERE id=?',(id,)).fetchone()
            if not row:raise ValueError('任务不存在。')
            q=self.quota(row['owner'],db)
            if not q['enabled']:raise QueueFull('此用户代码已停用。')
            if row['started_at'] is None:
                if (q['limit'] and q['used']>=q['limit']) or (q['global_limit'] and q['global_used']>=q['global_limit']):
                    raise QueueFull('今日处理额度已用完。')
                db.execute('UPDATE tasks SET started_at=? WHERE id=?',(time.time(),id))

    def setting(self, key, value=None):
        with self.connect() as db:
            if value is not None:
                db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key,str(value)))
            row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
            return row['value'] if row else None

    def claim(self):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            paused = db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()
            if paused and paused[0] == '1':
                return None
            # Also protect against accidental simultaneous calls inside one worker process.
            if db.execute("SELECT 1 FROM tasks WHERE state='running' LIMIT 1").fetchone():
                return None
            row = db.execute("SELECT * FROM tasks WHERE state='queued' ORDER BY seq LIMIT 1").fetchone()
            if row:
                quota=self.quota(row['owner'],db)
                if row['started_at'] is None and ((quota['limit'] and quota['used']>=quota['limit']) or (quota['global_limit'] and quota['global_used']>=quota['global_limit'])):
                    db.execute("UPDATE tasks SET state='cancelled',outcome='cancelled',error='开始处理前额度已调整或用完。',finished_at=?,updated=? WHERE id=?",(time.time(),time.time(),row['id']))
                    return None
                user=db.execute('SELECT enabled FROM users WHERE id=?',(row['owner'],)).fetchone()
                if user and not user['enabled']:
                    db.execute("UPDATE tasks SET state='cancelled',outcome='cancelled',finished_at=?,updated=? WHERE id=?",(time.time(),time.time(),row['id']))
                    return None
                db.execute("UPDATE tasks SET state='running',phase='starting',started_at=COALESCE(started_at,?),updated=? WHERE id=?", (time.time(),time.time(),row['id']))
            return dict(row) if row else None

    def cancel(self, id):
        with self.connect() as db:
            db.execute("UPDATE tasks SET state=CASE WHEN state IN ('queued','uploading') THEN 'cancelled' ELSE state END,"
                       "outcome=CASE WHEN state IN ('queued','uploading') THEN 'cancelled' ELSE outcome END,"
                       "finished_at=CASE WHEN state IN ('queued','uploading') THEN ? ELSE finished_at END,"
                       "cancel_requested=1,updated=? WHERE id=? AND state NOT IN ('completed','failed','cancelled','expired')",
                       (time.time(),time.time(),id))

    def recover(self):
        # Never automatically replay a possibly billed interrupted request.
        with self.connect() as db:
            db.execute("UPDATE tasks SET state='failed',outcome='failed',finished_at=?,error='worker 中断；不会自动重试可能已计费的请求。',updated=? WHERE state='running'", (time.time(),time.time()))

    def cleanup(self, retention_hours=24):
        try:
            with worker_lock(self.root,'cleanup.lock'):
                self._cleanup_impl(retention_hours)
            return True
        except RuntimeError:
            return False

    def _cleanup_impl(self, retention_hours=24):
        cutoff = time.time() - retention_hours * 3600
        with self.connect() as db:
            rows=[dict(x) for x in db.execute("SELECT * FROM tasks WHERE (state IN ('completed','failed','cancelled') AND COALESCE(finished_at,updated)<?) OR (state='uploading' AND updated<?)",
                                             (cutoff,time.time()-3600))]
        for row in rows:
            stale_upload = row['state'] == 'uploading' and row['updated'] < time.time() - 3600
            expired = row['state'] in TERMINAL[:-1] and (row['finished_at'] or row['updated']) < cutoff
            if not (stale_upload or expired):
                continue
            self.archive_usage(row['id'])
            target = self.task_dir(row['id'])
            # Verified absolute task directory; never traverse an external symlink.
            if target.exists() and not target.is_symlink() and target.resolve().parent == (self.root/'tasks').resolve():
                shutil.rmtree(target)
            with self.connect() as db:
                db.execute("UPDATE tasks SET state='expired',outcome=CASE WHEN outcome='' THEN state ELSE outcome END,submitted_ip='',updated=? WHERE id=?", (time.time(),row['id']))

    def archive_usage(self, id):
        calls=tokens=0
        for file in self.task_dir(id).glob('analysis/*/usage.jsonl'):
            for line in file.read_text(encoding='utf-8').splitlines():
                try:
                    usage=json.loads(line).get('usage',{})
                    calls+=1
                    tokens+=sum(int(r.get('total_tokens') or 0) for r in (usage if isinstance(usage,list) else [usage]))
                except (ValueError,TypeError):pass
        if calls:
            self.update(id,usage_calls=calls,usage_tokens=tokens)


@contextmanager
def worker_lock(root: Path, name='worker.lock'):
    """OS lock survives no crash marker: released by the kernel on process exit."""
    path = root / name
    stream = path.open('a+b')
    if path.stat().st_size == 0:
        stream.write(b'0')
        stream.flush()
    stream.seek(0)
    acquired = False
    try:
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            raise RuntimeError('已有 worker 占用此队列；全局最多运行一个。') from None
        yield
    finally:
        if acquired:
            stream.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_UN)
        stream.close()
