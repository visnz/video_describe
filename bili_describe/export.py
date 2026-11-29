"""Explicit deliverable allowlist. Source media, keys and API caches are never archived."""
from __future__ import annotations

import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED

from PIL import Image

from .util import read_json, write_json, write_text

DOCUMENTS = {'summary.md','tutorial.md','evidence.md','checkpoints.md','notes.md','narrative.md','narrative-summary.md'}
STRUCTURED = {'rough.json','detailed.json','narrative-rough.json','narrative-detailed.json'}


def package_result(job: Path, destination: Path, quality=85) -> Path:
    job, destination = job.resolve(), destination.resolve()
    if destination.exists():
        raise ValueError('结果目录已存在；不覆盖旧交付。')
    destination.mkdir(parents=True)
    mapping = {}
    for folder in ('frames','crops'):
        source = job / folder
        if source.is_symlink():
            raise ValueError('不打包符号链接。')
        if not source.exists():
            continue
        for p in sorted(source.iterdir()):
            if p.suffix.lower() not in ('.jpg','.jpeg','.png','.webp'):
                continue
            if p.is_symlink() or not p.resolve().is_relative_to(job):
                raise ValueError('图片路径越界。')
            relative = f'{folder}/{p.stem}.webp'
            target = destination / relative
            target.parent.mkdir(exist_ok=True)
            with Image.open(p) as im:
                im.convert('RGB').save(target, 'WEBP', quality=quality, method=6)
            mapping[f'{folder}/{p.name}'] = relative

    def rewrite(value):
        if isinstance(value, str):
            # Only rewrite known exported paths. Do not reinterpret transcript text or colors.
            for old, new in mapping.items():
                value = value.replace(old,new)
            return value
        if isinstance(value, list):
            return [rewrite(x) for x in value]
        if isinstance(value, dict):
            return {k:rewrite(v) for k,v in value.items()}
        return value

    for name in sorted(DOCUMENTS | STRUCTURED | {'transcript.json'}):
        source = job / name
        if not source.exists():
            continue
        if source.is_symlink():
            raise ValueError('结果文件不能为符号链接。')
        if name == 'transcript.json':
            # Preserve original bytes, including all original speech and timestamps.
            (destination/name).write_bytes(source.read_bytes())
        elif source.suffix == '.json':
            write_json(destination/name,rewrite(read_json(source)))
        else:
            write_text(destination/name,rewrite(source.read_text(encoding='utf-8-sig')))
    manifest = read_json(job/'manifest.json')
    clean = {k:manifest[k] for k in ('duration','source_name','sha256','frames') if k in manifest}
    write_json(destination/'manifest.json',rewrite(clean))
    write_text(destination/'README.txt','从 summary.md 开始；完整步骤见 tutorial.md，原文和截图见 evidence.md。\n图片已转为 WebP；压缩图不替代服务端原图。未经过软件复刻验证。\n不含源视频、音轨、密钥或 API 缓存。\n')
    archive = destination.parent / 'result.zip'
    temporary = archive.with_suffix('.zip.tmp')
    with ZipFile(temporary,'w') as z:
        for p in sorted(destination.rglob('*')):
            if p.is_file():
                z.write(p,p.relative_to(destination).as_posix(),
                        compress_type=ZIP_STORED if p.suffix=='.webp' else ZIP_DEFLATED)
    temporary.replace(archive)
    return archive
