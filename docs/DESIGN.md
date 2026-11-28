# 设计与研究

方案记录日期：2026-11-28。采用独立 Python 工程，复用 FFmpeg、Pillow 和可选 OCR/下载库。没有复制下列项目的实现代码。

## 开源参考

| 项目 | 参考点 | 本项目取舍 |
|---|---|---|
| [BiliNote](https://github.com/JefferyHcool/BiliNote) | 视频转写、截图笔记、多模型调用 | 不引入完整前后端，先验证 Blender 教程质量 |
| [video-to-note](https://github.com/like-attract/video-to-note) | 字幕优先、长视频分块、Agent 接入 | 逐窗口保留完整步骤，避免最终摘要覆盖后半段 |
| [course2md](https://github.com/mizorewww/course2md) | 课程管理、截图与转写关联、断点继续 | Blender 小幅界面变化不等于翻页，使用基础抽帧加步骤复核 |
| [vid2guide](https://github.com/jiangsai1979/vid2guide) | 操作步骤识别、低置信度画面复核 | 增加参数来源、状态、节点连接和严格证据 ID 校验 |

## 云平台

统一使用百炼同一业务空间的 Key。语音与视觉/文本采用不同请求路径，但用户只配置 Key 和域名。

| 工作 | 默认模型 | 协议 |
|---|---|---|
| 转写 | `qwen-audio-3.1-asr-flash` | DashScope HTTP/SSE，180秒 WAV片段；原 Fun-ASR 接入也保留 |
| 画面与操作 | `qwen4-max` | Chat Completions，截图 Data URI；按用户免费列表调整 |
| 概览 | `qwen4-max` | Chat Completions，仅总结章节，不改写全部步骤；优先使用用户确认的免费额度 |

默认模型可在环境变量中替换。模型是否可用、计费和权限以目标业务空间为准。

官方依据：

- [API Key](https://help.aliyun.com/zh/model-studio/get-api-key)
- [Fun-ASR-Flash HTTP API](https://help.aliyun.com/zh/model-studio/fun-asr-flash-recorded-speech-recognition-http-api)
- [语音模型和输入限制](https://help.aliyun.com/zh/model-studio/non-realtime-speech-recognition-user-guide)
- [视觉接口](https://help.aliyun.com/zh/model-studio/qwen-vl-compatible-with-openai)
- [文本生成](https://help.aliyun.com/zh/model-studio/text-generation)
- [RapidOCR](https://rapidai.github.io/RapidOCRDocs/main/en/install_usage/rapidocr/usage/)

## 证据和输出

转写 T编号与帧 F编号构成来源。逐步校验引用是否存在、时间是否合理、参数来源是否包含在步骤证据内。`observed` 表示输入材料直接支持，不表示操作已经在 Blender 中完成。

领域词表用于语音识别候选，补充背景用于解释，均不能凭空证明视频中存在操作。看不清的参数保留待核对。详细版的复核只更新既有步骤，不允许删掉步骤。最终文本模型只写概览，具体步骤由程序直接排版，减少长课程被二次压缩的问题。

## 后续重点

### 0.2.0 通用复现层

内容类型（教程/叙事）、软件上下文（Blender/SpeedTree/其他）和证据来源（字幕/语音/纯画面）独立选择。共用媒体、证据 ID、逐窗记录、状态变化、复现入口与缓存；软件特有的节点端口规则只在对应软件和受支持版本上应用。

教程最终汇总请求读取少量关键画面与原始口述，重新审阅逐窗结论，生成附加的 `reproduction_observations`。本地校验后得到 `reproduction`，由程序排版 `summary.md`；全部 `chapters/steps` 仍保留在详细输出。未知节点组、未知版本、没有配音等情况不能靠模型常识补齐。

旧 JSON 不必迁移即可重新排版。人工审阅可用 `render --reproduction-spec` 导入有来源的规格，不重跑云请求。具体限制和冰材质回归见 [RELIABILITY.md](RELIABILITY.md)。

### 后续评估方向

1. 用真实10–40分钟教程评估步骤完整性、术语、数字和节点插口。
2. 增加画面区域变化检测，捕捉快速菜单与参数变化；目前仍以定时抽帧和步骤补图为主。
3. 增加局部音频二次识别、官方手册版本检索。
4. 提取跨课依赖与统一资产清单，再接入课程检索。
5. 扩展练习场景规格，按真实教程生成可验证的小案例。
6. Web MVP 已在0.3.0加入；后续优先评估实际提炼质量和小内存服务器运行，再考虑 MCP。
