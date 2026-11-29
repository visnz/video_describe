from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    root: Path
    password_hash: str = ''
    admin_hash: str = ''
    secret_key: str = ''
    upload_bytes: int = 256 * 1024**2
    task_bytes: int = 1024**3
    max_seconds: int = 1800
    task_timeout: int = 7200
    max_pending: int = 10
    per_owner: int = 1
    max_calls: int = 120
    retention_hours: int = 24
    secure_cookie: bool = False
    trust_proxy: bool = False
    min_free_bytes: int = 512 * 1024**2
    allow_upload: bool = False
    download_cache_hours: int = 24
    allow_shared_password: bool = False
    daily_limit: int = 2
    global_daily_limit: int = 10
    session_hours: int = 48
    local_mode: bool = False

    def __post_init__(self):
        if self.local_mode:
            self.daily_limit=self.global_daily_limit=0
            self.secure_cookie=False

    @classmethod
    def from_env(cls, local_mode=None):
        from werkzeug.security import generate_password_hash
        if local_mode is None:
            local_mode=os.environ.get('BILI_DESCRIBE_LOCAL_MODE')=='1'
        password = os.environ.get('WEB_PASSWORD','')
        admin = os.environ.get('WEB_ADMIN_PASSWORD','')
        for value in (password, admin):
            if not local_mode and value and len(value) < 12:
                raise ValueError('Web 口令至少12个字符；请通过服务器环境配置。')
        return cls(
            root=Path(os.environ.get('WEB_DATA_DIR','local-data' if local_mode else 'web-data')).resolve(),
            password_hash=os.environ.get('WEB_PASSWORD_HASH','') or (generate_password_hash(password) if password else ''),
            admin_hash=os.environ.get('WEB_ADMIN_PASSWORD_HASH','') or (generate_password_hash(admin) if admin else ''),
            secret_key=os.environ.get('WEB_SECRET_KEY',''),
            upload_bytes=int(os.environ.get('WEB_MAX_UPLOAD_MB','256'))*1024**2,
            task_bytes=int(os.environ.get('WEB_MAX_TASK_MB','1024'))*1024**2,
            max_seconds=int(os.environ.get('WEB_MAX_VIDEO_SECONDS','1800')),
            task_timeout=int(os.environ.get('WEB_TASK_TIMEOUT','7200')),
            max_pending=int(os.environ.get('WEB_MAX_PENDING','10')),
            per_owner=int(os.environ.get('WEB_MAX_PER_SESSION','1')),
            max_calls=int(os.environ.get('WEB_MAX_CALLS','120')),
            retention_hours=int(os.environ.get('WEB_RETENTION_HOURS','24')),
            secure_cookie=False if local_mode else os.environ.get('WEB_SECURE_COOKIE')=='1',
            trust_proxy=False if local_mode else os.environ.get('WEB_TRUST_PROXY')=='1',
            min_free_bytes=int(os.environ.get('WEB_MIN_FREE_MB','512'))*1024**2,
            allow_upload=os.environ.get('WEB_ALLOW_UPLOAD','1' if local_mode else '0')=='1',
            download_cache_hours=int(os.environ.get('WEB_DOWNLOAD_CACHE_HOURS','24')),
            allow_shared_password=os.environ.get('WEB_ALLOW_SHARED_PASSWORD','0')=='1',
            daily_limit=0 if local_mode else int(os.environ.get('WEB_USER_DAILY_LIMIT','2')),
            global_daily_limit=0 if local_mode else int(os.environ.get('WEB_GLOBAL_DAILY_LIMIT','10')),
            session_hours=int(os.environ.get('WEB_SESSION_HOURS','48')),
            local_mode=local_mode)
