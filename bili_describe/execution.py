"""Source-linked execution guidance; these rules are not tutorial observations."""
from __future__ import annotations

from pathlib import Path

from .util import clock, read_json, write_text


def execution_guide():
    return ['## 复刻 Agent 先读', '',
        '- **以外观和制作进度为验收目标，参数是有来源的起点。** 每完成一个结构/造型/材质阶段，就查看该阶段教程截图并检查当前结果；不要只在最后看成品，也不要只凭参数写入成功继续。',
        '- 对照时尽量统一视角、缩放和显示模式，比较轮廓、相对尺寸、数量/分布、弯曲方向与材质纹理。单次只改一组相关变量，记录差异再进入下一阶段；若需要调整教程参数，明确记录为复刻调整。',
        '- UI显示名不等于文件/API属性键。写入前先核对软件版本、节点身份、完整路径及空格、单位/基准/正方向、枚举文字、标量或曲线类型和依赖顺序；未知时先查接口/做小范围验证，不能盲写数字或猜模板内部ID。',
        '- 被遮挡的连线/父子关系不能当确定拓扑；材质、贴图、UV与灯光会影响外观。若交付要求生长/展开动画，还要分别对照起始、中间、结束状态，静态模型完成不等于动画完成。',
        '- 能查看图片时必须实际查看；无法查看则写“未做视觉核对”，不得把参数一致、节点数量一致或成功导出称为外观匹配。保存阶段对照记录即可，反馈时无需附图。', '']


def feedback_guide():
    return ['## 给提炼工具的反馈（默认纯文字）', '',
        '反馈只需覆盖出问题的阶段，不必复述全篇。图片可选，**没有图片也可反馈**；请保留以下字段：', '',
        '```text',
        '环境/目标：软件版本、操作方式（UI/API/文件）、要复现的阶段；若涉及动画写明交付目标。',
        '定位：章节/步骤、节点ID、属性完整路径（保留空格）、教程帧号或时间点；未显示的路径不要猜。',
        '核对范围：教程图已查看/未查看，当前结果已查看/未查看；参考图可读内容或遮挡处。',
        '差异：教程该阶段的外观/进度是什么，当前具体哪里不同（如朝向、比例、数量、形态、纹理）；无法观察就写未知。',
        '尝试与结果：原设置→改了什么→可观察结果；列出有效/无效尝试，不只给最终猜测。',
        '接口实测（如有）：实际属性键/枚举文字/值类型，如何验证（UI读回、接口返回、导出后的外观）；不附整份私有文件。',
        '依据类别：教程画面/口述确认；本版本软件实测；推测/尚未验证。三类分开写。',
        '需修正：错误归属/缺路径/单位基准/枚举/依赖/拓扑/资源/动画/缺关键图；修正建议及仍未知的内容。',
        '```', '',
        '只提供文字时，用帧号/时间点与具体外观描述代替附件；不能因无法附图而省略“是否真的看过”。软件实测结论不自动成为教程原值，个案结论也不自动推广到其他版本或教程。', '']


def render_checkpoints(job: Path, document: dict, manifest: dict):
    from .render import cell
    frames={f['id']:f for f in manifest['frames']}
    lines=['# 阶段对照表', '',
           '本表是完整逐窗记录的查图索引；章节摘要/结果仍是AI提炼，须看原图核对。阶段图只代表注明的实际时刻，不自动等于最终状态。没有自动执行或视觉匹配结论。', '',
           '| 阶段 | 操作时间范围 | 过程记录的预期结果（待图核对） | 教程参考图/实际时刻 |', '|---|---|---|---|']
    for n,chapter in enumerate(document.get('chapters',[]),1):
        steps=chapter.get('steps',[])
        if not steps:
            lines.append(f'| {n}. {cell(chapter.get("title","章节"))} | 未提取 | 未提取有效步骤 | 请回查 evidence.md |')
            continue
        last=steps[-1]
        cited=[frames[r] for r in last.get('evidence_ids',[]) if r in frames]
        inside=[f for f in cited if last['start']<=f['time']<=last['end']]
        frame=max(inside,key=lambda f:f['time']) if inside else min(cited,key=lambda f:abs(f['time']-last['end'])) if cited else None
        ref=(f'[{frame["id"]} · {clock(frame["time"])}]({frame["path"]})'+('；邻近引用图，不在该步骤区间内' if not inside else '')) if frame else '缺少该阶段引用图，请回查原视频/证据'
        span=f'{clock(min(s["start"] for s in steps))}–{clock(max(s["end"] for s in steps))}'
        lines.append(f'| {n}. {cell(chapter.get("title","章节"))} | {span} | {cell(last.get("result","未知"))} | {ref} |')
    lines+=['', '每阶段记录：参考帧/时间 → 是否实际看图 → 当前外观与进度 → 具体差异 → 调整项 → 调整结果 → 是否仍待核对。',
            '这是章节级索引；章节内部新增结构、显著变形或材质变化时，仍须打开tutorial.md对应步骤的引用图，不能等到章末才看图。',
            '反馈不强制附当前截图；可在执行端保存截图或用文字记录。未查看当前结果或教程图时不能标记“视觉通过”。', '', '[完整步骤](tutorial.md) · [原始证据](evidence.md)', '']
    write_text(job/'checkpoints.md','\n'.join(lines))
