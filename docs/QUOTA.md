# 免费额度与模型切换

默认模型根据用户2026-11-28给出的免费额度列表选择：

| 环节 | 默认 | 同能力候选 |
|---|---|---|
| 语音识别 | qwen-audio-3.1-asr-flash | 可扩展相同原生HTTP/SSE协议的ASR |
| 看图与步骤 | qwen4-max | qwen3.8-max-0902、qwen3.8-omni-flash |
| 文字概览 | qwen4-max | qwen3.8-max-0902 |

Qwen4-Max支持图片、视频与文本输入。Omni候选使用流式文本输出。qwen-image是生图，qwen-mt是翻译，TTS是语音合成，都不作为截图理解或转写的通用替代。

`quota.local.json` 仅保存本地额度快照、到期时间与候选池，默认不进入Git。模型之间的额度独立；同一模型可能被其他项目共同消耗，因此本地状态不是实时余额证明。

- `warn`：优先登记有效免费候选；候选未确认免费、已过期或耗尽时，在真正发起请求前提示可能按量计费。
- `free-only`：非有效免费状态不发起新请求。缓存读取仍然允许。
- 本地日期已过期，优先切换有效免费候选。
- 平台返回 `AllocationQuota.FreeTierOnly` 等额度错误，记录耗尽状态并切换同能力候选。普通鉴权错误不会被误当成额度错误。
- 所有候选不可用时停止，保留已完成结果。不会通过关闭平台“用完即停”来继续收费。
- `.jsonl`记录为本次运行的提示和事件，不等于平台账单。

平台默认可能在免费额度耗尽后直接按量计费，普通成功响应不保证告知这次是否免费。要可靠避免无提示付费，需要在控制台开启相应模型的“用完即停”；本地 `free-only` 本身无法阻止一个过时快照被平台按量结算。

当前默认ASR支持本地音频直接提交。filetrans需要音频公网URL，streaming/message需要不同传输适配，不会仅替换型号后硬发不兼容请求。

官方依据：

- [新人免费额度与用完即停](https://help.aliyun.com/zh/model-studio/new-free-quota)
- [Qwen4-Max能力](https://help.aliyun.com/zh/model-studio/qwen4-max)
- [Qwen-Audio-ASR HTTP](https://help.aliyun.com/zh/model-studio/qwen-audio-asr-http-api)
- [Qwen-Omni](https://help.aliyun.com/zh/model-studio/qwen-omni)
