"""Metadata-only durable API audit; never stores request bodies or credentials."""
import json
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path


def record(job, model, stage, status, usage=None, started=None, http_status=None, call_id=None):
    job=Path(job).resolve()
    # Task jobs: private/tasks/ID/analysis/JOB. CLI jobs keep their own audit DB.
    task=next((p for p in job.parents if p.parent.name=='tasks'),None)
    root=task.parent.parent if task else job
    root.mkdir(parents=True,exist_ok=True)
    def numeric_usage(value):
        if isinstance(value,list):return [numeric_usage(v) for v in value]
        if not isinstance(value,dict):return None
        return {k:v for k,v in value.items() if k in ('prompt_tokens','completion_tokens','total_tokens','input_tokens','output_tokens') and isinstance(v,(int,float)) and not isinstance(v,bool)}
    usage=numeric_usage(usage)
    identifier=call_id or uuid.uuid4().hex
    with closing(sqlite3.connect(root/'api-audit.sqlite3',timeout=15)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,task_id TEXT,model TEXT,stage TEXT,status TEXT,created REAL,elapsed REAL,http_status INTEGER,usage TEXT)')
        db.execute('INSERT OR REPLACE INTO calls VALUES(?,?,?,?,?,?,?,?,?)',(identifier,task.name if task else '',str(model)[:120],str(stage)[:80],status,started or time.time(),max(0,time.time()-started) if started else None,http_status,json.dumps(usage,ensure_ascii=False) if usage is not None else None))
        db.commit()
    return identifier


def rows(root):
    path=Path(root)/'api-audit.sqlite3'
    if not path.exists():return []
    with closing(sqlite3.connect(path,timeout=15)) as db:
        db.row_factory=sqlite3.Row
        return [dict(r) for r in db.execute('SELECT * FROM calls ORDER BY created DESC LIMIT 200')]
