"""Small persistent FIFO; only the lock-holding worker may execute jobs."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

TERMINAL = ('completed', 'failed', 'cancelled', 'expired')


class QueueFull(ValueError):
    pass


class TaskQueue:
    def __init__(self, root: Path, max_pending=10, per_owner=3):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / 'queue.sqlite3'
        self.max_pending, self.per_owner = max_pending, per_owner
        with self.connect() as db:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS tasks (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                owner TEXT NOT NULL, title TEXT NOT NULL, state TEXT NOT NULL,
                phase TEXT NOT NULL DEFAULT '', options TEXT NOT NULL,
                created REAL NOT NULL, updated REAL NOT NULL, error TEXT NOT NULL DEFAULT '',
                cancel_requested INTEGER NOT NULL DEFAULT 0);
              CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            ''')
            columns={row['name'] for row in db.execute('PRAGMA table_info(tasks)')}
            if 'submitted_ip' not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN submitted_ip TEXT NOT NULL DEFAULT ''")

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
            active = db.execute("SELECT owner FROM tasks WHERE state IN ('uploading','queued','running')").fetchall()
            if len(active) >= self.max_pending or sum(x['owner'] == owner for x in active) >= self.per_owner:
                raise QueueFull('队列已满，请等当前任务完成后再提交。')
            self.task_dir(id).mkdir(parents=True,exist_ok=True)
            db.execute('INSERT INTO tasks(id,owner,title,state,options,created,updated,submitted_ip) VALUES(?,?,?,?,?,?,?,?)',
                       (id, owner, title[:180], 'uploading' if uploading else 'queued', json.dumps(options), now, now,submitted_ip))
        return id

    def get(self, id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM tasks WHERE id=?', (id,)).fetchone()
        return dict(row) if row else None

    def rows(self):
        with self.connect() as db:
            return [dict(x) for x in db.execute('SELECT * FROM tasks ORDER BY seq DESC LIMIT 100')]

    def update(self, id, **fields):
        if set(fields) - {'state','phase','error','cancel_requested','title'}:
            raise ValueError('不允许修改该任务字段。')
        fields['updated'] = time.time()
        with self.connect() as db:
            db.execute('UPDATE tasks SET ' + ','.join(f'{k}=?' for k in fields) + ' WHERE id=?', [*fields.values(), id])

    def ready(self, id):
        with self.connect() as db:
            db.execute("UPDATE tasks SET state='queued', updated=? WHERE id=? AND state='uploading'", (time.time(),id))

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
                db.execute("UPDATE tasks SET state='running',phase='starting',updated=? WHERE id=?", (time.time(),row['id']))
            return dict(row) if row else None

    def cancel(self, id):
        with self.connect() as db:
            db.execute("UPDATE tasks SET state=CASE WHEN state IN ('queued','uploading') THEN 'cancelled' ELSE state END,"
                       "cancel_requested=1,updated=? WHERE id=? AND state NOT IN ('completed','failed','cancelled','expired')",
                       (time.time(),id))

    def recover(self):
        # Never automatically replay a possibly billed interrupted request.
        with self.connect() as db:
            db.execute("UPDATE tasks SET state='failed',error='worker 中断；不会自动重试可能已计费的请求。',updated=? WHERE state='running'", (time.time(),))

    def cleanup(self, retention_hours=72):
        cutoff = time.time() - retention_hours * 3600
        with self.connect() as db:
            rows=[dict(x) for x in db.execute("SELECT * FROM tasks WHERE (state IN ('completed','failed','cancelled') AND updated<?) OR (state='uploading' AND updated<?)",
                                             (cutoff,time.time()-3600))]
        for row in rows:
            stale_upload = row['state'] == 'uploading' and row['updated'] < time.time() - 3600
            expired = row['state'] in TERMINAL[:-1] and row['updated'] < cutoff
            if not (stale_upload or expired):
                continue
            target = self.task_dir(row['id'])
            # Verified absolute task directory; never traverse an external symlink.
            if target.exists() and not target.is_symlink() and target.resolve().parent == (self.root/'tasks').resolve():
                shutil.rmtree(target)
            with self.connect() as db:
                db.execute("UPDATE tasks SET state='expired',title='结果已过期',options='{}',error='',submitted_ip='',updated=? WHERE id=?", (time.time(),row['id']))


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
