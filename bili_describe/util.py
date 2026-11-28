from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from contextlib import contextmanager
from pathlib import Path


def load_env(path: Path = Path('.env')) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        os.environ.setdefault(key.strip(), value.strip().strip('\"').strip("'"))


def read_json(path: Path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write_json(path: Path, value) -> None:
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(value, encoding='utf-8', newline='\n')
    temporary.replace(path)


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def slug(value: str) -> str:
    value = re.sub(r'[^\w.-]+', '-', value, flags=re.UNICODE).strip('-.')[:70]
    return value or 'video'


def natural_key(value):
    return [int(x) if x.isdigit() else x.casefold() for x in re.split(r'(\d+)', str(value))]


def command(args: list[str], timeout: int = 1800) -> str:
    if os.environ.get('BILI_LOCAL_MEDIA_ONLY')=='1' and Path(args[0]).stem in ('ffmpeg','ffprobe'):
        args=[args[0],'-protocol_whitelist','file,pipe',*args[1:]]
    if os.environ.get('FFMPEG_THREADS') and Path(args[0]).stem=='ffmpeg':
        threads=str(max(1,min(16,int(os.environ['FFMPEG_THREADS']))))
        args=[args[0],'-threads',threads,'-filter_threads',threads,*args[1:-1],'-threads',threads,args[-1]]
    try:
        result = subprocess.run(args, capture_output=True, text=True, encoding='utf-8',
                                errors='replace', timeout=timeout, check=False)
    except FileNotFoundError:
        raise RuntimeError(f'找不到程序：{args[0]}，请安装并加入 PATH。') from None
    if result.returncode:
        raise RuntimeError(f'{Path(args[0]).name} 执行失败：{result.stderr[-1800:]}')
    return result.stdout


def clock(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f'{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}'


@contextmanager
def job_lock(job: Path):
    lock = job / '.running'
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise RuntimeError(f'任务已被占用：{job}。若上次异常退出，确认无进程后删除 .running。') from None
    os.close(fd)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)
