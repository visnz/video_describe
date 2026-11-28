"""Runs inside a disposable task subprocess, never inside an HTTP request."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .download_cache import DownloadCache
from .export import package_result
from .media import probe
from .pipeline import run_video
from .web_queue import TaskQueue, worker_lock
from .web_config import Settings


def execute_job(queue: TaskQueue, id: str, settings: Settings):
    queue.daily_limit=settings.daily_limit
    queue.global_daily_limit=settings.global_daily_limit
    queue.begin_execution(id)
    row=queue.get(id)
    options=json.loads(row['options'])
    root=queue.task_dir(id)
    if options['kind']=='url':
        queue.update(id,phase='downloading')
        def metadata(info):
            title=str(info.get('title') or '').strip()
            if title:
                queue.update(id,title=title[:180])
        cache=DownloadCache(settings.root,settings.download_cache_hours)
        cache.cleanup(queue)
        with cache.acquire(options['url'],settings.upload_bytes,settings.max_seconds,on_metadata=metadata,queue=queue) as video:
            process_video(video,queue,id,settings,options,root)
    else:
        video=root/'input'/options['filename']
        process_video(video,queue,id,settings,options,root)


def process_video(video,queue,id,settings,options,root):
    queue.update(id,phase='checking')
    info=probe(video)
    if info['duration']>settings.max_seconds or info['width']>3840 or info['height']>2160:
        raise ValueError('视频超过时长或4K分辨率限制。')
    queue.update(id,phase='processing')
    silent=not options['voice']
    job=run_video(video,root/'analysis',mode='both',software=options['software'],
        provider='visual' if silent else 'auto', window=30 if silent else 60,
        frame_interval=2 if silent else 12, max_calls=settings.max_calls,
        do_refine=options['software']=='blender', source_url=options.get('url',''))
    queue.update(id,phase='packaging')
    package_result(job,root/'result')
    queue.archive_usage(id)


if __name__=='__main__':
    settings=Settings.from_env()
    from .pipeline import redact_error
    try:
        with worker_lock(settings.root,'execution.lock'):
            execute_job(TaskQueue(settings.root),sys.argv[1],settings)
    except Exception as exc:
        queue=TaskQueue(settings.root)
        from .util import write_json
        phase=(queue.get(sys.argv[1]) or {}).get('phase','')
        write_json(queue.task_dir(sys.argv[1])/'failure.json',{'error':redact_error(exc)[:1000],'phase':phase})
        queue.update(sys.argv[1],error=redact_error(exc)[:1000])
        print(redact_error(exc),file=sys.stderr)
        raise SystemExit(1)
