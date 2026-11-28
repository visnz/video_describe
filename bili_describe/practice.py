from __future__ import annotations

import math
import os
import shutil
from pathlib import Path

from .util import command, read_json


def validate_spec(spec: dict) -> dict:
    if not isinstance(spec, dict) or not isinstance(spec.get('objects'), list) or not 1 <= len(spec['objects']) <= 30:
        raise ValueError('练习规格需要1–30个基础物体。')
    for obj in spec['objects']:
        if obj.get('kind') not in ('cube', 'sphere', 'cylinder', 'plane', 'torus'):
            raise ValueError('练习规格只支持 cube/sphere/cylinder/plane/torus。')
        for field, default in (('location', [0, 0, 0]), ('rotation', [0, 0, 0]), ('scale', [1, 1, 1])):
            value = obj.setdefault(field, default)
            if not isinstance(value, list) or len(value) != 3 or any(
                    isinstance(x, bool) or not isinstance(x, (float, int)) or not math.isfinite(x) or abs(x) > 10000 for x in value):
                raise ValueError(f'{field} 需要3个有限数值。')
            if field == 'scale' and any(x <= 0 for x in value):
                raise ValueError('scale 必须为正。')
        material = obj.setdefault('material', {})
        color = material.setdefault('color', [.3, .55, .8, 1])
        if not isinstance(color, list) or len(color) != 4 or any(not isinstance(x, (float, int)) or not 0 <= x <= 1 for x in color):
            raise ValueError('材质颜色需要4个0–1数值。')
        roughness = material.setdefault('roughness', .45)
        if not isinstance(roughness, (float, int)) or not 0 <= roughness <= 1:
            raise ValueError('roughness 必须为0–1数值。')
        bevel = obj.get('bevel', 0)
        if not isinstance(bevel, (float, int)) or not 0 <= bevel <= 10:
            raise ValueError('bevel 必须为0–10数值。')
    return spec


def build_practice(spec_path: Path, output: Path) -> Path:
    validate_spec(read_json(spec_path))
    executable = os.environ.get('BLENDER_EXE') or shutil.which('blender')
    if not executable or not Path(executable).is_file():
        raise ValueError('请在 .env 中填写 BLENDER_EXE，指向 blender.exe。')
    if output.suffix.lower() != '.blend':
        raise ValueError('练习输出必须为 .blend。')
    if output.exists():
        raise ValueError('输出工程已经存在，请指定新的 --output。')
    output.parent.mkdir(parents=True, exist_ok=True)
    script = Path(__file__).with_name('blender_scene.py')
    command([executable, '--background', '--factory-startup', '--python-exit-code', '1',
             '--python', str(script), '--', str(spec_path.resolve()), str(output.resolve())])
    if not output.exists():
        raise RuntimeError('Blender 未生成预期工程。')
    return output.resolve()
