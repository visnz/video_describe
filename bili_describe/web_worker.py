from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time

from .pipeline import redact_error
from .web_config import Settings
from .web_queue import TaskQueue, worker_lock
from .download_cache import DownloadCache


def terminate_tree(process):
    if process.poll() is not None:
        return
    if os.name=='nt':
        subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=15)
    else:
        os.killpg(process.pid,signal.SIGTERM)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        if os.name!='nt':
            os.killpg(process.pid,signal.SIGKILL)
        else:
            process.kill()
        process.wait(timeout=10)


class Worker:
    def __init__(self,settings: Settings,execute=None):
        self.settings=settings
        self.queue=TaskQueue(settings.root,settings.max_pending,settings.per_owner,settings.daily_limit,settings.global_daily_limit)
        self.stop=threading.Event()
        self.execute=execute or self.subprocess_job

    def subprocess_job(self,id):
        directory=self.queue.task_dir(id)
        env=os.environ.copy()
        env['WEB_DATA_DIR']=str(self.settings.root)
        env['BILI_DESCRIBE_LOCAL_MODE']='1' if self.settings.local_mode else '0'
        env['FFMPEG_THREADS']='1'
        env['OMP_NUM_THREADS']='1'
        env['BILI_LOCAL_MEDIA_ONLY']='1'
        env['PYTHONUNBUFFERED']='1'
        with (directory/'worker.log').open('ab') as log:
            process=subprocess.Popen([sys.executable,'-m','bili_describe.web_runner',id],
                stdout=log,stderr=log,env=env,start_new_session=os.name!='nt',
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name=='nt' else 0)
            started=time.monotonic()
            try:
                while process.poll() is None:
                    self.queue.setting('heartbeat',time.time())
                    row=self.queue.get(id)
                    if row['cancel_requested'] or self.stop.is_set():
                        raise InterruptedError('任务已取消；已发送的云请求可能仍会计费。')
                    if time.monotonic()-started>self.settings.task_timeout:
                        raise TimeoutError('任务执行超时，已终止处理进程。')
                    size=sum(p.stat().st_size for p in directory.rglob('*') if p.is_file())
                    if size>self.settings.task_bytes:
                        raise ValueError('任务占用空间超过服务器限制。')
                    self.stop.wait(1)
                if process.returncode:
                    error=self.queue.get(id)['error']
                    raise RuntimeError(error or '处理失败；管理员可在服务器查看脱敏日志。')
            finally:
                terminate_tree(process)

    def run_one(self):
        row=self.queue.claim()
        if not row:
            return False
        id=row['id']
        try:
            self.execute(id)
            if not (self.queue.task_dir(id)/'result.zip').is_file():
                raise RuntimeError('未生成完整结果包。')
            if self.queue.get(id)['cancel_requested']:
                raise InterruptedError('任务已取消。')
            self.queue.update(id,state='completed',phase='done')
        except InterruptedError as exc:
            self.queue.update(id,state='cancelled',phase='',error=redact_error(exc))
        except Exception as exc:
            self.queue.update(id,state='failed',error=redact_error(exc))
        finally:
            self.queue.archive_usage(id)
        return True

    def run(self,once=False):
        with worker_lock(self.settings.root):
            self.queue.recover()
            cache=DownloadCache(self.settings.root,self.settings.download_cache_hours)
            cleaned_at=0
            try:
                while not self.stop.is_set():
                    self.queue.setting('heartbeat',time.time())
                    self.queue.cleanup(self.settings.retention_hours)
                    if time.monotonic()-cleaned_at >= 60:
                        cache.cleanup(self.queue)
                        cleaned_at=time.monotonic()
                    try:
                        # An orphan task child from an abruptly killed worker can still be alive.
                        # Wait for its kernel execution lock rather than starting parallel work.
                        with worker_lock(self.settings.root,'execution.lock'):
                            pass
                    except RuntimeError:
                        self.stop.wait(1)
                        if once:
                            break
                        continue
                    if not self.run_one():
                        self.stop.wait(1)
                    if once:
                        break
            finally:
                self.queue.setting('heartbeat','0')


def main(once=False,local_mode=False):
    worker=Worker(Settings.from_env(local_mode=local_mode))
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:worker.stop.set())
    worker.run(once)
