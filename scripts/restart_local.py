"""Run by the Windows desktop user to replace an older local background service.

Only processes recorded in this checkout and whose executable is its exact venv
Python may be stopped. No credentials are embedded, printed, or regenerated.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


ROOT=Path(__file__).resolve().parent.parent


def executable(pid):
    from ctypes import wintypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    handle=kernel.OpenProcess(0x1000,False,pid)
    if not handle:
        if ctypes.get_last_error()==87:return None  # Process already exited.
        raise RuntimeError(f'Cannot inspect PID {pid}; refusing to stop it.')
    try:
        size=wintypes.DWORD(32768);buffer=ctypes.create_unicode_buffer(size.value)
        if not kernel.QueryFullProcessImageNameW(handle,0,buffer,ctypes.byref(size)):
            raise RuntimeError(f'Cannot verify executable for PID {pid}.')
        return Path(buffer.value).resolve()
    finally:kernel.CloseHandle(handle)


def main():
    if os.name!='nt':raise RuntimeError('This launcher is for the local Windows checkout only.')
    os.chdir(ROOT);sys.path.insert(0,str(ROOT))
    from bili_describe import __version__
    from bili_describe.web_queue import TaskQueue,worker_lock
    data=ROOT/'web-data';python=(ROOT/'.venv/Scripts/python.exe').resolve()
    if not python.is_file():raise RuntimeError('Local .venv is missing; install Web extras first.')
    auth=json.loads((data/'local-auth.json').read_text(encoding='utf-8'))
    if not auth.get('admin_hash'):raise RuntimeError('Local administrator configuration is missing.')
    queue=TaskQueue(data)
    with queue.connect() as db:
        if db.execute("SELECT 1 FROM tasks WHERE state='running' LIMIT 1").fetchone():
            raise RuntimeError('A video is running. Wait for it to finish before restarting.')
    meta_file=data/'local-processes.json'
    meta=json.loads(meta_file.read_text(encoding='utf-8'))
    pids=[meta.get('web'),meta.get('worker'),*meta.get('legacy_web_processes',[])]
    # Verify every target before stopping any. Never kill by a generic process name.
    targets=[]
    for pid in dict.fromkeys(p for p in pids if p):
        if not isinstance(pid,int) or pid<=0 or pid==os.getpid():raise RuntimeError('Invalid recorded process ID.')
        path=executable(pid)
        if path is None:continue
        if path!=python:raise RuntimeError(f'PID {pid} does not belong to this checkout; refusing to stop it.')
        targets.append(pid)
    for pid in targets:
        result=subprocess.run([str(Path(os.environ['SystemRoot'])/'System32/taskkill.exe'),'/PID',str(pid),'/T','/F'],
                              capture_output=True,timeout=20)
        if result.returncode and executable(pid) is not None:
            raise RuntimeError(f'Windows refused to stop PID {pid}. No replacement was started.')
    for lock in ('worker.lock','execution.lock'):
        with worker_lock(data,lock):pass
    env=os.environ.copy()
    env.update(WEB_DATA_DIR=str(data),WEB_ADMIN_PASSWORD_HASH=auth['admin_hash'],
               WEB_ALLOW_SHARED_PASSWORD='0',WEB_RETENTION_HOURS='24',WEB_DOWNLOAD_CACHE_HOURS='24',
               WEB_MAX_PER_SESSION='1',WEB_GLOBAL_DAILY_LIMIT='10',WEB_SESSION_HOURS='48',PYTHONIOENCODING='utf-8')
    env_file=ROOT/'.env' if (ROOT/'.env').exists() else ROOT.parent/'.env'
    processes={}
    for name,extra in [('web',['serve','--host','127.0.0.1','--port','8766']),('worker',['worker'])]:
        with (data/f'local-{name}-current.log').open('ab') as log:
            process=subprocess.Popen([str(python),'-m','bili_describe','--env-file',str(env_file),*extra],
                                     cwd=ROOT,env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
        processes[name]=process
        meta[name]=process.pid
    meta.update(port=8766,legacy_web_processes=[])
    meta_file.write_text(json.dumps(meta),encoding='utf-8')
    for _ in range(40):
        try:
            with urllib.request.urlopen('http://127.0.0.1:8766/healthz',timeout=1) as r:
                if json.load(r).get('version')==__version__:
                    print(f'Ready: http://127.0.0.1:8766/login (version {__version__})')
                    print('Use the full character-name + 20-character login code. Existing codes are unchanged.')
                    return
        except OSError:pass
        if processes['web'].poll() is not None:break
        time.sleep(.25)
    raise RuntimeError('Web did not start. See web-data/local-web-current.log; do not start another copy blindly.')


if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('Restart failed:',str(exc));raise SystemExit(1)
