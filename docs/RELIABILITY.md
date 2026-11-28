# 复现可靠性与冰材质回归

2026-11-28。本轮先保证可追溯和最小交付，不以报告生成代替软件验证。

## 错误从哪里来

回查原包 `result/frames` 与本地原请求缓存，发现：

| 错误 | 首次产生与传播 | 修复方向 |
|---|---|---|
| 4.200 归到 Mapping.Scale | 第二窗口初次 analyze 已误归属；refine 仍写 Mapping，仅把来源改到02:27 | 实例 ID、明确字段归属；Mapping 向量形状检查；同名参数不合并 |
| Bump.Vector | 第三窗口 analyze 将口述“矢量接过来”解析为 Bump.Vector；refine 保留 | 用可见端点重查；已知版本节点接口检查隔离不存在端口 |
| Ramp 接 Strength | 第三窗口 refine 写入；04:29可见实际进入 Height | 禁止从“强度/形态”的自然语言直接猜端口；保留图像依据 |
| Vector Math Add | 最后窗口 analyze 提供原片不存在的替代操作；refine 又加推荐补充 | 最终状态汇总，排除试错和无来源替代方案；Normal 端点逐线确认 |
| Value 0.236 被写作 RGB 200 | 最后窗口 refine 凭常识换算 | 原始 HSV/通道/范围/编码记录；阻止自动颜色转换字段 |

旧校验仅确认编号、时间和 JSON 字段合法，没有保证所引图片真的支持数值及接线；有证据编号并不等于内容正确。

## 实现变化

- 保留 `chapters/steps` 与原文件名，增加 `reproduction_observations`（原始候选）与 `reproduction`（校验、归并后的入口规格）。教程最后一轮概览请求改为带关键截图的复现审阅，不删除逐窗口记录；叙事流程不变。
- 同一节点参数、同一目标端口按证据时间归并；temporary 不进入末态；后续未知不能回退成较早确定值。相同时刻冲突保留双方并降为未知。无效参数被隔离，不恢复较早值冒充末态。
- visual/speech 确认分别要求图像/文字证据；时间落在所引证据范围内。最后汇总只接受本轮实际提供的图片，不能借用未看到的图号声称画面确认。
- 可见显示名接口表仅覆盖 Blender 4.0 部分节点。不生成内部 socket identifier。其他版本/类型不静默当作已验证。接口检查只排除部分不可能结果，不能代替图像识别，也不禁止其他教程确实将颜色接入 Strength。
- 关键截图候选按步骤引用覆盖度选取，保留首尾，总数上限8；入口默认仅嵌入效果和全图，局部图用链接按需看。不是每个抽帧再生成一份分析报告。
- `--asr visual` 跳过 ASR。`--software` 选择软件上下文；非 Blender 不加载其词表、复核提示和接口规则。可调抽帧间隔；快速演示中未捕获的动作保留未知。

## 冰材质人工回查结果

本地运行：`python examples/ice_review.py --source "解压包/result"`，输出 `result/ice-reviewed/summary.md`。不附私有视频、原模型、HDR 或请求缓存到 Git。

- 02:27（F0000147740）：Mapping.Scale=(1,1,1)，noise_roughness.Scale=4.200。Detail 此时2.000，03:19已为8.000；不取中间值冒充末态。
- 03:19（F0000199620）：Mapping 进入两个 Noise 的 Vector，噪波输入 Bump.Height。没有 Bump.Vector。
- 04:29（F0000269700）：下方噪波分为直接 Height 与经 Ramp 的 Height 两路；不能把 Noise.Roughness=0.800 写到 BSDF。
- 04:46（F0000286700）：HSV 的 Value=0.236、H/S=0、Alpha=1；编码未确认，不给 RGB 换算。
- 05:00（F0000300130）：形态层 bump_shape（后添加，Strength=0.2）→细节层 bump_detail（先添加，Strength=0.1）→BSDF，端口均为 Normal。
- 开场00:00为材质.006，末段为材质.010；开场完整拓扑可供对照，不能据此覆盖重建过程的参数。开场下方 Noise.Scale=4.000 与后续4.200均保留说明。

原始 `transcript.json` 原字节复制不改写；保留全部4窗口/26步骤。纠正过程文件中的已知误述，旧结构化过程留在本地 `history/detailed.original.json`，默认不读取。

## 验证边界

自动测试使用合成证据元数据与模拟响应，覆盖参数归属、端口隔离、颜色原读数、时间更新、冲突、断开、不同软件及无配音模式。此案例回查由人工查看来源截图完成，尚未对改进后的提示词重新调用云模型做真实端到端识别，也未在 Blender 或 SpeedTree 中执行复刻。

没有优化前后完整“提炼＋下游执行”的实测 token/费用数据，不声称节省百分比。已减少的是默认查阅入口、默认内嵌截图和重复的章节概述；有问题直接链接到具体画面。新带图汇总可能增加单次视觉输入，稠密抽帧也会增加费用。

## 仍不能可靠保证

部分遮挡或交叉连线、截图间快速改值、未知节点组内部、精确基础色、未随结果提供的 HDR/原模型、色彩管理和灯光尺度。接口表与来源编号检查不能证明画面识别正确，需继续用真实样本评估。

接口参考：[Bump](https://docs.blender.org/manual/en/4.0/render/shader_nodes/vector/bump.html)、[Mapping](https://docs.blender.org/manual/en/4.0/render/shader_nodes/vector/mapping.html)、[Noise](https://docs.blender.org/manual/en/4.0/render/shader_nodes/textures/noise.html)、[Color Ramp](https://docs.blender.org/manual/en/4.0/render/shader_nodes/converter/color_ramp.html)。仅作接口约束，不作为教程发生某操作的证据。
