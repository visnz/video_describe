"""Runs inside a disposable task subprocess, never inside an HTTP request."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .download import download_video
from .export import package_result
from .media import probe
from .pipeline import run_video
from .web_queue import TaskQueue, worker_lock
from .web_config import Settings


def execute_job(queue: TaskQueue, id: str, settings: Settings):
    row=queue.get(id)
    options=json.loads(row['options'])
    root=queue.task_dir(id)
    if options['kind']=='url':
        queue.update(id,phase='downloading')
        video=download_video(options['url'],root/'input',settings.upload_bytes,settings.max_seconds)
    else:
        video=root/'input'/options['filename']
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


if __name__=='__main__':
    settings=Settings.from_env()
    from .pipeline import redact_error
    try:
        with worker_lock(settings.root,'execution.lock'):
            execute_job(TaskQueue(settings.root),sys.argv[1],settings)
    except Exception as exc:
        print(redact_error(exc),file=sys.stderr)
        raise SystemExit(1)
