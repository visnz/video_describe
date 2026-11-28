"""Private bearer codes: persistent identity, hashed storage, no credentials in filenames."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
import uuid
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

from .web_queue import TaskQueue


class Users:
    def __init__(self, root):
        self.queue=TaskQueue(root)

    def get(self, id):
        with self.queue.connect() as db:
            row=db.execute('SELECT * FROM users WHERE id=?',(id,)).fetchone()
            return dict(row) if row else None

    def authenticate(self, code):
        if not isinstance(code,str) or len(code)>256:
            return None
        digest=hashlib.sha256(code.encode()).hexdigest()
        with self.queue.connect() as db:
            row=db.execute('SELECT * FROM users WHERE code_digest=? AND enabled=1',(digest,)).fetchone()
        return dict(row) if row and check_password_hash(row['password_hash'],code) else None

    def generate(self, names, limit=2):
        result=[]
        for name in names:
            if not re.fullmatch(r'[\w\u4e00-\u9fff]{1,20}',name):
                raise ValueError('角色前缀只允许汉字、字母、数字和下划线。')
            id=uuid.uuid4().hex
            code=name+'-'+secrets.token_urlsafe(15)  # Exactly 20 Base64URL characters, 120 random bits.
            row=dict(id=id,label=name+'-'+id[:6],code_digest=hashlib.sha256(code.encode()).hexdigest(),
                     password_hash=generate_password_hash(code),enabled=1,daily_limit=limit,created=time.time())
            self.import_rows([row])
            result.append((row,code))
        return result

    def import_rows(self, rows):
        with self.queue.connect() as db:
            for r in rows:
                if not re.fullmatch(r'[a-f0-9]{32}',r['id']) or not re.fullmatch(r'[a-f0-9]{64}',r['code_digest']):
                    raise ValueError('用户文件格式无效。')
                if not isinstance(r['daily_limit'],int) or r['daily_limit']<0 or r['enabled'] not in (0,1):
                    raise ValueError('用户限额/状态无效。')
                old=db.execute('SELECT code_digest FROM users WHERE id=?',(r['id'],)).fetchone()
                if old and old['code_digest']!=r['code_digest']:
                    raise ValueError('已有用户身份不一致，拒绝覆盖。')
                db.execute('INSERT OR IGNORE INTO users(id,label,code_digest,password_hash,enabled,daily_limit,created) VALUES(?,?,?,?,?,?,?)',
                           tuple(r[k] for k in ('id','label','code_digest','password_hash','enabled','daily_limit','created')))

    def configure(self, id, limit=None, enabled=None):
        if self.get(id) is None:
            raise ValueError('找不到该用户 ID。')
        if limit is not None and limit<0:
            raise ValueError('限额不能小于0；0表示不限。')
        with self.queue.connect() as db:
            if limit is not None:db.execute('UPDATE users SET daily_limit=? WHERE id=?',(limit,id))
            if enabled is not None:db.execute('UPDATE users SET enabled=? WHERE id=?',(int(enabled),id))


def download_name(row):
    # The label is a public account reference, NOT the bearer login code.
    title=re.sub(r'[\x00-\x1f<>:"/\\|?*]', '_', row['title']).strip(' .')[:90] or '视频教程'
    label=re.sub(r'[^\w\u4e00-\u9fff-]', '_', row.get('user_label',''))[:40] or '旧用户'
    return f'{title}_{label}_{row["id"][:8]}.zip'


def command(args):
    from .web_config import Settings
    store=Users(Settings.from_env().root)
    if args.users_action=='generate':
        output=args.output.resolve(); export=args.export.resolve()
        if output==export or output.exists() or export.exists():
            raise ValueError('输出文件已存在或路径相同；不覆盖已有访问代码。')
        limits=args.daily_limits or [args.daily_limit]*len(args.names)
        if len(limits)!=len(args.names) or any(v<0 for v in limits):
            raise ValueError('额度必须与角色前缀一一对应，且不能为负数。')
        rows=[item for name,limit in zip(args.names,limits) for item in store.generate([name],limit)]
        output.parent.mkdir(parents=True,exist_ok=True);export.parent.mkdir(parents=True,exist_ok=True)
        with output.open('x',encoding='utf-8') as f:
            f.write('私密访问代码：每人分配一条，不要公开；角色+20位随机字符串是完整登录凭证。\n\n')
            for row,code in rows:
                f.write(row['label']+'（每天'+(str(row['daily_limit'])+'条' if row['daily_limit'] else '不限个人条数')+'）\n'+code+'\n\n')
        with export.open('x',encoding='utf-8') as f:
            json.dump([r for r,c in rows],f,ensure_ascii=False,indent=2)
        print(f'已生成 {len(rows)} 个用户；明文代码仅写入指定私密文件，未打印。')
    elif args.users_action=='import':
        store.import_rows(json.loads(args.file.read_text(encoding='utf-8-sig')))
        print('用户已导入（已有相同ID不覆盖其停用状态和额度）。')
    elif args.users_action=='list':
        with store.queue.connect() as db:
            for row in db.execute('SELECT id,label,enabled,daily_limit FROM users ORDER BY created'):
                print(json.dumps(dict(row),ensure_ascii=False))
    else:
        store.configure(args.id,args.daily_limit,False if args.disable else True if args.enable else None)
        print('用户设置已更新。')
