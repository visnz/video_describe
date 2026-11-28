"""Manually reviewed ice CASE, not rules for other tutorials. No network/Blender calls.

Run from repository root:
    python examples/ice_review.py --source <unpacked-result-directory>
"""
from __future__ import annotations

import argparse
import copy
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bili_describe.pipeline import compact_summary
from bili_describe.render import render_document
from bili_describe.reproduction import build_handoff, evidence_index
from bili_describe.util import file_hash, read_json, write_json


def fact(value, ref=None, state='final', basis='visual', **extra):
    ids = [ref] if isinstance(ref, str) else (ref or [])
    at = int(next((x[1:] for x in ids if x.startswith('F')), '0')) / 1000
    return dict(value=value, evidence_ids=ids, at=at, basis=basis if ids else 'unknown', state=state, **extra)


def spec():
    scale = 'F0000147740'
    rough = 'F0000199620'
    height = 'F0000269700'
    final = 'F0000300130'
    color = 'F0000286700'
    def setting(name, value, ref, state='final', **kwargs):
        return dict(name=name, **fact(value, ref, state, **kwargs))
    def node(id, type, role, ref, settings=()):
        return dict(id=id, type=type, identity=fact(role, ref), settings=list(settings))
    def link(a, out, b, inp, ref, state='final'):
        return dict(from_node=a, from_socket=out, to_node=b, to_socket=inp,
                    **fact(f'{a}.{out} → {b}.{inp}', ref, state))
    return {
        'software_version': 'Blender 4.0',
        'goal': fact('浅蓝透射冰材质：斑块粗糙度与两层串联凹凸；以结尾预览为匹配目标。', final),
        'environment': [
            fact('Blender 4.0；Cycles。', 'F0000024000'),
            fact('Film Transparent 与 Transparent Glass 开启。', 'F0000035090'),
            fact('世界使用 studio012.hdr，Background Strength 1.500，世界 Mapping Z Rotation -21°；有面光。', 'F0000035090'),
            fact('色彩管理 View Transform/Look、面光功率与尺寸、模型尺度：未知。', basis='unknown')],
        'resources': [fact('当前交付只有分析结果和截图，未附原 .blend、原猴头模型和 studio012.hdr；无法保证灯光/环境完全匹配。', basis='unknown')],
        'nodes': [
            node('coord', 'Texture Coordinate', '材质坐标节点；使用 Object 输出', rough),
            node('mapping', 'Mapping', '材质映射；不是世界 HDR 的 Mapping', rough, [
                setting('Scale', '(1, 1, 1)', scale, 'earlier', unit='无量纲', note='末段未展示该节点数值；不能把相邻 Noise 的标量抄到这里。')]),
            node('noise_roughness', 'Noise Texture', '上方噪波，驱动粗糙度', rough, [
                setting('Scale', '4.200', scale, 'earlier', unit='无量纲'),
                setting('Detail', '2.000', scale, 'temporary'),
                setting('Detail', '8.000', rough, 'earlier'),
                setting('Roughness', '0.500', rough, 'earlier')]),
            node('ramp_roughness', 'Color Ramp', '上方粗糙度色阶', final, [
                setting('Interpolation', 'Linear', final),
                setting('Stop 0 Position', '0.552', final, unit='0..1'),
                setting('Stop 1 Position', '0.657', scale, 'earlier', unit='0..1'),
                setting('Stop 0 Color', '黑色，精确颜色通道未读出', 'F0000167500', 'earlier',
                        is_color=True, representation={'raw':'黑色色块','model':'unknown','channel':'unknown','encoding':'unknown','range':'unknown'})]),
            node('noise_detail', 'Noise Texture', '下方噪波；同时驱动直接凹凸与形态色阶', height, [
                setting('Scale', '4.200', height, 'earlier', note='开场另一材质下方 Noise 为 4.000；不能据开场覆盖此读数。'),
                setting('Detail', '8.000', height, 'earlier'),
                setting('Roughness', '0.800', height, 'earlier', note='这是 Noise 参数，不是 BSDF Roughness。')]),
            node('ramp_shape', 'Color Ramp', '下方凹凸形态色阶', final, [
                setting('Interpolation', 'Linear', final),
                setting('Stop 0 Position', '0.461', height, 'earlier', unit='0..1'),
                setting('Stop 1 Position', '0.778', final, unit='0..1'),
                setting('Stop 1 Color', 'H=0.000, S=0.000, Value=0.236, Alpha=1.000', color, 'earlier',
                        is_color=True, representation={'raw':'0.236','model':'HSV','channel':'Value','encoding':'unknown','range':'0..1'},
                        note='画面是 HSV 面板；不生成 RGB 0..255 换算。结尾色块仍灰，但精确值未再次展开。')]),
            node('bump_shape', 'Bump', '下方、后添加的形态层；最终串联的第一层', final, [
                setting('Strength', '0.200', final), setting('Distance', '1.000', final, unit='教程界面距离值')]),
            node('bump_detail', 'Bump', '上方、先添加的细节层；最终串联的第二层', final, [
                setting('Strength', '0.100', final), setting('Distance', '1.000', final, unit='教程界面距离值')]),
            node('bsdf', 'Principled BSDF', '表面着色器', final, [
                setting('Transmission Weight', '1.000', final), setting('IOR', '1.450', final),
                setting('Base Color', '浅蓝；精确 RGB/HSV 未确认', final, 'unknown', basis='unknown',
                        is_color=True, representation={'raw':'浅蓝色块','model':'unknown','channel':'unknown','encoding':'unknown','range':'unknown'})]),
            node('output', 'Material Output', '材质输出', final)],
        'links': [
            link('coord', 'Object', 'mapping', 'Vector', rough),
            link('mapping', 'Vector', 'noise_roughness', 'Vector', rough),
            link('mapping', 'Vector', 'noise_detail', 'Vector', rough),
            link('noise_roughness', 'Fac', 'ramp_roughness', 'Fac', rough),
            link('ramp_roughness', 'Color', 'bsdf', 'Roughness', final),
            link('noise_detail', 'Fac', 'bump_detail', 'Height', height),
            link('noise_detail', 'Fac', 'ramp_shape', 'Fac', height),
            link('ramp_shape', 'Color', 'bump_shape', 'Height', color),
            link('bump_shape', 'Normal', 'bsdf', 'Normal', 'F0000294000', 'temporary'),
            link('bump_shape', 'Normal', 'bump_detail', 'Normal', final),
            link('bump_detail', 'Normal', 'bsdf', 'Normal', final),
            link('bsdf', 'BSDF', 'output', 'Surface', final)],
        'screenshots': [
            {'evidence_id': final, 'purpose':'effect', 'note':'最终预览和串联末态；左侧上游有裁切'},
            {'evidence_id':'F0000000000','purpose':'graph','note':'开场完整拓扑参考（材质.006）；并非末尾材质.010参数表，须结合05:00末态'},
            {'evidence_id':scale,'purpose':'detail','note':'02:27 参数归属：Mapping 三分量与 Noise 标量'},
            {'evidence_id':height,'purpose':'detail','note':'04:29 上游分支、Height 端口和黑色标位置'},
            {'evidence_id':color,'purpose':'detail','note':'04:46 HSV 原读数及 Color Ramp → Height'}],
        'steps': [
            fact('创建表中节点并按稳定 ID 标记；先搭 Object → Mapping → 两个 Noise 分支。', rough),
            fact('用 noise_roughness → ramp_roughness 控制 BSDF.Roughness；不要改成 BSDF 常量 0.8。', final),
            fact('noise_detail 一路接 bump_detail.Height，另一路经 ramp_shape 接 bump_shape.Height。', height),
            fact('bump_shape.Normal → bump_detail.Normal → bsdf.Normal；分别设置 Strength 0.2 与 0.1，接好 BSDF → Output。', final),
            fact('设置已确认的透射、IOR 与环境条件；先对照末态预览，再按下列待确认项处理视觉差异。', final)],
        'unknowns': [
            fact('末尾没有一张完整全图：上游连接沿02:27–04:29追踪、下游以05:00为准；抽帧间是否有遗漏修改仍有风险。', [rough,height,final]),
            fact('基础色精确通道、粗糙度色阶两端的精确颜色、灯光尺寸/功率与原模型尺度未确认。', basis='unknown'),
            fact('开场下方 Noise.Scale=4.000，重建片段读数=4.200；它们是不同材质状态，保留差别，不自动覆盖。', ['F0000000000',height])],
    }


def corrected_process(document):
    result = copy.deepcopy(document)
    steps = [s for c in result['chapters'] for s in c['steps']]
    fixes = {
        4: ('设置基础玻璃材质参数', ['设置 Transmission Weight=1；Base Color 为浅蓝，精确颜色未知。'], [], []),
        9: ('调整 Noise 的缩放与细节', ['Noise.Scale 在02:27为4.200；Mapping.Scale=(1,1,1)。', 'Noise.Detail 在02:27为2.000，后续03:19画面为8.000。'], [], []),
        15: ('将 Mapping 接入新 Noise 的 Vector', ['Mapping.Vector → noise_detail.Vector；Height 由 Noise.Fac 驱动。'], [], []),
        17: ('调整 Noise 的 Roughness', ['调整 noise_detail.Roughness 为0.800；不是把 BSDF.Roughness 设为0.800。'], [], []),
        22: ('将色阶接到凹凸 Height', ['ramp_shape.Color → bump_shape.Height；04:29选中的是黑色色标，Position=0.461。'], [], []),
        24: ('记录色阶的原始 HSV 读数', ['04:46 HSV 面板 H=0.000、S=0.000、Value=0.236、Alpha=1.000；编码未知，不换算 RGB。'], [], []),
        25: ('降低形态层 Bump 强度', ['后添加的 bump_shape.Strength=0.200；bump_detail.Strength=0.100。'], [], []),
        26: ('将两层 Bump 串联', ['bump_shape.Normal → bump_detail.Normal → bsdf.Normal。'], [], []),
    }
    for number, (title, actions, parameters, connections) in fixes.items():
        s = steps[number-1]
        s.update(title=title, actions=actions, parameters=parameters, connections=connections,
                 supplemental_actions=[], state='该条旧分析已回查修订，节点 ID 和取值依据见 summary.md。',
                 result='对照默认复现入口与指定截图核对。', status='uncertain',
                 uncertainties=['过程记录包含中间状态；最终复现以 summary.md 为准。'])
    for c in result['chapters']:
        c['summary'] = '保留本时间窗口的过程记录；最终参数、稳定节点 ID 和连接表见 summary.md。'
        c['prerequisites'] = []
        c['gaps'] = ['旧窗口推测不作为复现依据；具体未确认项集中在 summary.md。']
    result['overview'] = '浅蓝透射冰材质、斑块粗糙度和两层串联凹凸。先读 summary.md。'
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--output', type=Path, default=Path('result/ice-reviewed'))
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError('目标已存在，请用新目录以保留已有结果。')
    args.output.mkdir(parents=True)
    for name in ('frames','crops'):
        if (args.source/name).exists():
            shutil.copytree(args.source/name, args.output/name)
    shutil.copyfile(args.source/'transcript.json', args.output/'transcript.json')
    frames = [{'id':p.stem,'time':int(p.stem[1:])/1000,'path':f'frames/{p.name}'}
              for p in sorted((args.output/'frames').glob('F*.jpg'))]
    old = read_json(args.source/'detailed.json')
    write_json(args.output/'history'/'detailed.original.json', old)
    write_json(args.output/'manifest.json', {'source_name':'Blender真实冰材质讲解.mp4',
               'duration':303.701333,'sha256':old.get('source_sha256','unknown'), 'frames':frames})
    raw = spec()
    handoff = build_handoff(raw, evidence_index(args.output))
    document = corrected_process(old)
    document.update(reproduction_observations=raw, reproduction=handoff, practice_verified=False)
    write_json(args.output/'reproduction-spec.json', raw)
    write_json(args.output/'detailed.json', document)
    write_json(args.output/'rough.json', compact_summary(document))
    render_document(args.output, document, 'detailed')
    render_document(args.output, document, 'rough')
    assert file_hash(args.source/'transcript.json') == file_hash(args.output/'transcript.json')
    print(args.output/'summary.md')


if __name__ == '__main__':
    main()
