"""Private 24-hour source-video cache, leased for the full processing lifetime."""
from __future__ import annotations

import hashlib
import json
import shutil
import time
import urllib.parse
from contextlib import contextmanager
from pathlib import Path

from .download import download_video, resolve_short_url, validate_bilibili_url
from .media import VIDEO_EXTENSIONS, probe
from .util import file_hash, read_json, write_json
from .web_queue import TaskQueue, worker_lock


class DownloadCache:
    def __init__(self, root: Path, hours=24, clock=time.time):
        if hours <= 0:
            raise ValueError('下载缓存时间必须大于0。')
        self.private = root.resolve()
        self.root = self.private / 'download-cache'
        self.locks = self.private / 'download-cache-locks'
        self.root.mkdir(parents=True, exist_ok=True)
        self.locks.mkdir(parents=True, exist_ok=True)
        self.seconds, self.clock = hours * 3600, clock

    def canonical(self, url):
        # Direct BV/av links never require a network request on a cache hit.
        normalized = validate_bilibili_url(url)
        if urllib.parse.urlsplit(normalized).hostname != 'b23.tv':
            return normalized
        alias = self.private / 'download-aliases.json'
        with self.lease('aliases'):
            aliases = read_json(alias) if alias.exists() else {}
            item = aliases.get(normalized)
            if item and self.clock() - item['created'] < self.seconds:
                return validate_bilibili_url(item['url'])
            resolved = resolve_short_url(normalized)
            aliases[normalized] = {'url': resolved, 'created': self.clock()}
            write_json(alias, {k:v for k,v in aliases.items() if self.clock()-v['created'] < self.seconds})
            return resolved

    @staticmethod
    def key(url):
        return hashlib.sha256(url.encode()).hexdigest()

    @contextmanager
    def lease(self, key, wait=True):
        lock = worker_lock(self.locks, key + '.lock')
        deadline = time.monotonic() + (30 if wait else 0)
        while True:
            try:
                lock.__enter__()
                break
            except RuntimeError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.1)
                lock = worker_lock(self.locks, key + '.lock')
        try:
            yield
        finally:
            lock.__exit__(None, None, None)

    def remove(self, entry):
        # Only one verified direct cache directory may be recursively removed.
        if entry.is_symlink() or entry.resolve().parent != self.root.resolve():
            raise ValueError('拒绝清理缓存目录以外的路径。')
        if entry.exists():
            shutil.rmtree(entry)

    def metadata(self, entry):
        try:
            info = read_json(entry / 'cache.json')
            name = info['filename']
            if not isinstance(name, str) or Path(name).name != name or '/' in name or '\\' in name:
                return None
            video = entry / name
            if video.is_symlink() or not video.is_file() or video.stat().st_size != info['size']:
                return None
            return info
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def expired(self, info):
        return self.clock() >= float(info['downloaded_at']) + self.seconds

    def adopt(self, entry, url, queue, max_bytes, max_seconds):
        """Move a valid already-downloaded legacy task input; do not download it again."""
        if queue is None:
            return None
        for row in queue.rows():
            if row['state'] in ('running', 'uploading', 'expired') or self.clock()-row['created'] >= self.seconds:
                continue
            try:
                options = json.loads(row['options'])
                if options.get('kind') != 'url' or validate_bilibili_url(options.get('url','')) != url:
                    continue
                folder = queue.task_dir(row['id']) / 'input'
                videos = [p for p in folder.iterdir() if p.suffix.lower() in VIDEO_EXTENSIONS and p.is_file()]
                if len(videos) != 1:
                    continue
                video = videos[0]
                if video.is_symlink() or video.resolve().parent != folder.resolve() or not 0 < video.stat().st_size <= max_bytes:
                    continue
                bounds = probe(video)
                if bounds['duration'] > max_seconds:
                    continue
                entry.mkdir(exist_ok=True)
                target = entry / video.name
                # Both absolute paths are confined to this private data directory.
                if not video.resolve().is_relative_to(self.private) or not target.resolve().is_relative_to(self.root):
                    raise ValueError('旧输入迁移路径越界。')
                shutil.move(str(video), str(target))
                for p in folder.iterdir():
                    if p.is_file() and not p.is_symlink() and p.suffix.lower() in ('.srt','.vtt'):
                        shutil.move(str(p), str(entry / p.name))
                return {'filename': target.name, 'title': row['title'], 'url': url, 'downloaded_at': row['created'],
                        'size': target.stat().st_size, 'sha256': file_hash(target)}
            except (OSError, ValueError, KeyError, RuntimeError):
                continue
        return None

    @contextmanager
    def acquire(self, url, max_bytes, max_seconds, on_metadata=None, queue=None, downloader=None):
        canonical = self.canonical(url)
        entry = self.root / self.key(canonical)
        with self.lease(entry.name):
            info = self.metadata(entry)
            if info and (self.expired(info) or file_hash(entry / info['filename']) != info['sha256']):
                self.remove(entry)
                info = None
            hit = info is not None
            if info is None:
                info = self.adopt(entry, canonical, queue, max_bytes, max_seconds)
                hit = info is not None
            if info is None:
                entry.mkdir(exist_ok=True)
                # Mark interrupted downloads so abandoned partial files also expire.
                write_json(entry / 'started.json', {'created': self.clock()})
                title = ''
                def metadata(value):
                    nonlocal title
                    title = str(value.get('title') or '')[:180]
                    if on_metadata:
                        on_metadata(value)
                video = (downloader or download_video)(canonical, entry, max_bytes, max_seconds, on_metadata=metadata)
                if video.resolve().parent != entry.resolve() or video.is_symlink():
                    raise ValueError('下载器返回了缓存目录以外的文件。')
                info = {'filename': video.name, 'title': title, 'url': canonical, 'downloaded_at': self.clock(),
                        'size': video.stat().st_size, 'sha256': file_hash(video)}
            else:
                if info['size'] > max_bytes or probe(entry / info['filename'])['duration'] > max_seconds:
                    raise ValueError('缓存视频超过当前任务限制。')
                if on_metadata:
                    on_metadata({'title': info['title']})
            write_json(entry / 'cache.json', info)
            print('复用视频下载缓存。' if hit else '视频已写入一天下载缓存。', flush=True)
            try:
                yield entry / info['filename']
            finally:
                # Expired mid-task? Delete only after the lease holder has finished reading.
                if self.expired(info):
                    self.remove(entry)

    def cleanup(self, queue=None):
        for entry in self.root.iterdir():
            if not entry.is_dir() or entry.is_symlink():
                continue
            try:
                with self.lease(entry.name, wait=False):
                    info = self.metadata(entry)
                    if info:
                        expired = self.expired(info)
                    else:
                        marker = entry / 'started.json'
                        created = read_json(marker)['created'] if marker.is_file() else entry.stat().st_mtime
                        expired = self.clock() >= created + self.seconds
                    if expired:
                        self.remove(entry)
            except (RuntimeError, OSError, ValueError, KeyError, TypeError):
                continue  # An active child owns this entry, or the filesystem is temporarily busy.
        if queue is not None:
            try:
                with worker_lock(self.private,'execution.lock'):
                    self.cleanup_legacy(queue)
            except RuntimeError:
                pass  # Includes an orphan pre-cache reader still using its task input.

    def cleanup_legacy(self, queue):
        # Pre-cache versions stored a separate source per task. Apply the same 24h policy.
        with queue.connect() as db:
            rows=[dict(r) for r in db.execute("SELECT * FROM tasks WHERE created<=? AND state NOT IN ('running','uploading')",(self.clock()-self.seconds,))]
        for row in rows:
            if json.loads(row['options']).get('kind') != 'url':
                continue
            folder = queue.task_dir(row['id']) / 'input'
            if folder.is_dir() and not folder.is_symlink() and folder.resolve().is_relative_to(self.private):
                shutil.rmtree(folder)
