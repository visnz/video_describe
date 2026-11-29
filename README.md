# video_describe

把本地软件教程视频整理成可回查来源的复现资料。执行 Agent 先读 `summary.md`：目标与环境、少量关键图、节点/实体参数、连线、最短施工顺序与待确认项。完整过程和原始证据按需查看。

支持带配音/字幕教程、无配音演示和独立的叙事整理模式。Blender 有专用提示和部分接口检查；SpeedTree 等软件沿用通用证据框架，不套用 Blender 节点规则。

提供 **CLI 和供少量朋友使用的 Web MVP**：登录、B站链接、统一单任务队列、在线浏览报告、下载 WebP ZIP。视频上传默认关闭，服务器空间允许时管理员可显式开启。Web 与 worker 独立运行，由 Nginx/Apache 反代。视频提炼不等于已在软件中验证，缺帧、遮挡和模糊数字仍可能造成信息不足。

0.4.3在复现入口加入“按阶段看图、以外观和进度验收”的执行约定及默认纯文字反馈模板。新增checkpoints.md阶段查图索引，参数支持完整路径、单位基准、枚举文字、模板/依赖及材质/动画依据，缺失项不补成事实。见 [复刻方法与反馈](docs/EXECUTION_FEEDBACK.md)。

0.5.1进一步要求复刻前明确核心目标、验收对象、必要依赖与辅助内容，可多目标/分阶段变化；演示载体不自动成为交付要求，范围不清或简化可能影响核心结果时先问用户取舍。该规则适用于所有教程领域，不是建模/材质二选一。

0.6.0：新增独立管理员后台 `/admin`，支持账号与额度、队列控制、空间清理、模型调用和操作记录。使用及升级注意事项见 [管理后台](docs/ADMIN.md)。

## 朋友本地部署：免登录（0.5.0）

**把 [本地 Agent 部署指南](docs/LOCAL_AGENT.md) 发给朋友的 Agent 即可。** 文档包含Git/Python/FFmpeg安装、venv、自己的百炼API申请与配置、离线验收、首次调用、日常启停和排错；可从文档开头复制完整任务给Agent。

本地安装Web依赖并使用local.env.example准备私有.env后，分别在两个终端启动：

```powershell
.\.venv\Scripts\python.exe -m bili_describe serve --local --host 127.0.0.1 --port 8765
.\.venv\Scripts\python.exe -m bili_describe worker --local
```

打开 http://127.0.0.1:8765 ，不需要用户代码或管理员口令，模型使用自己的API Key。只允许本机访问，不开放到公网/局域网；ECS继续使用下方认证模式，不加--local。本地默认支持上传与链接；本地模板数据目录为local-data。不要覆盖现有.env，也不要把Key发给Agent或提交Git。

## 服务器网页启动（0.5.0）

当前采用独立用户代码登录、2/5/不限三档个人额度、全站每日10条保护；队列显示公开用户编号，不显示IP。视频、报告、截图、ZIP全部仅保留一天，使用记录继续保留。ZIP下载名含视频标题和公开用户编号，完整登录代码不会泄露到文件名。部署/私密账号导入见 [朋友站升级说明](docs/FRIENDS.md)。

管理员设置：

登录凭证默认48小时到期，刷新/轮询不续期；到期重新输入完整用户代码。更新并重启Web后旧Cookie需重新验证。`GET /healthz`的version可确认实际运行版本。

本机已有后台旧进程时，只修改代码不会更新登录规则。在此前设置好的Windows本地工作副本，可由桌面用户双击 `重启本地服务.cmd`：仅检查并替换该工作副本记录的Python后台进程，保留账号和数据，仍使用8766；有运行中任务则拒绝重启。它依赖本机私有web-data/local-auth.json和local-processes.json，不是通用ECS部署命令。出现 Ready 后刷新登录页，输入“角色名-20位随机字符”，不要输入公开短编号。登录表单过期时现在返回可重新输入的页面，而非原始403 JSON。

```powershell
python -m pip install -e ".[web]"
python -m bili_describe hash-password
```

把管理员哈希填入 `.env` 的 `WEB_ADMIN_PASSWORD_HASH`。朋友使用 `users generate` 生成的独立代码；旧朋友共享口令默认关闭。百炼 Key 仍由服务器环境或本机 `.env` 提供，不放浏览器。

```powershell
# 两个终端、同一工作目录与环境
python -m bili_describe serve --host 127.0.0.1 --port 8765
python -m bili_describe worker
```

访问 http://127.0.0.1:8765 。提交后立即返回任务 ID，页面轮询；全局只处理一个视频。上传和结果位于私有 `WEB_DATA_DIR`，报告与截图需登录且验证任务所有权；管理员可查看全部任务和暂停队列。ZIP 保留完整步骤/转写，图像转 WebP，排除源视频、密钥和内部缓存。

视频上传默认关闭，仅接受B站链接。管理员查看公开用户编号、视频标题和来源链接，页面/API不返回提交IP。

0.3.3 队列改为表格，分列展示视频标题/任务 ID、状态/阶段、提交时间、操作；当前管理员另有用户编号列，失败原因可展开。同一视频同一分P的下载共享缓存24小时（`WEB_DOWNLOAD_CACHE_HOURS=24`），重复使用不续期；worker 每分钟检查过期清理，执行中保护到读取完成。旧任务中仍有效的已下载视频可复用，报告与 ZIP 继续按独立的24小时保留策略清理。缓存只节省下载，不代表跳过模型提炼或免除其费用。

0.3.4 复现入口改用参数/连线/疑点清单，避免再次发送每步长篇动作描述；完整章节仍保留。入口输出设置简短预算；若这一阶段截断或失败，仍交付完整步骤、证据和 ZIP，`summary.md` 明确标记“入口未完成”，不把缺失规格伪装成确认结果。

部署参数、健康接口、资源限制和 Ubuntu 服务样例见 [Web 使用与部署](docs/WEB.md)；`deploy/` 提供 systemd 和 Nginx 配置模板。目前未在目标 Ubuntu ECS 上实测。

## CLI 离线上手（本地网页部署优先看上方指南）

需要 Git、Python 3.11+、FFmpeg（含 ffprobe）。Windows 可先安装：

```powershell
winget install --id Python.Python.3.13 -e
winget install --id Gyan.FFmpeg -e
```

安装后重新打开终端：

```powershell
git clone https://github.com/visnz/video_describe.git
cd video_describe
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m bili_describe doctor
.\.venv\Scripts\python.exe -m bili_describe demo
```

这几步不需要密钥、不请求云端。`demo` 用合成视频检查 FFmpeg、字幕、截图和 Markdown，不能衡量真实教程的识别质量。终端打印输出目录，默认在 `runs/`。

macOS/Linux 先用系统包管理器安装 Python 与 FFmpeg；虚拟环境用 `python3 -m venv .venv`，之后的 Python 路径改成 `.venv/bin/python`。

## 配置百炼

媒体处理在本机，识别调用阿里云百炼。本地使用者配置自己的 Key；统一服务器部署时由管理员配置，Key 不放在浏览器或 Git 中。

```powershell
Copy-Item .env.example .env
```

编辑 `.env` 的 `DASHSCOPE_API_KEY` 和 `DASHSCOPE_HOST`。HOST 只填业务空间对应 HTTPS 域名，不带 `/api/v1` 或 `/compatible-mode/v1`；密钥、地域与业务空间需要匹配。`doctor` 只检查是否配置，不验证凭证。

默认沿用原型配置：ASR `qwen-audio-3.1-asr-flash`、视觉和概览 `qwen4-max`。**不保证每个账户都可用或免费**，请按控制台权限配置 `ASR_MODEL`、`VISION_MODEL`、`WRITER_MODEL`。模型权限和费用以自己的业务空间为准。

## 处理教程

以下命令在仓库根目录运行：

```powershell
# 只看时长与粗略请求估计，不收费
.\.venv\Scripts\python.exe -m bili_describe plan "D:\教程\材质.mp4"

# 配音教程：同名字幕优先，没有时调用 ASR
.\.venv\Scripts\python.exe -m bili_describe run "D:\教程\材质.mp4" --mode both

# 静音/只有配乐的 SpeedTree 快速演示
.\.venv\Scripts\python.exe -m bili_describe run "D:\教程\彼岸花.mp4" --software speedtree --asr visual --mode both --window 30 --frame-interval 2 --no-refine

# 其他软件的通用模式，不代表已有该软件专用校验器
.\.venv\Scripts\python.exe -m bili_describe run "D:\教程\演示.mp4" --software generic --asr visual --mode both --window 30

# 有字幕时生成纯离线原文笔记，不生成 AI 教程
.\.venv\Scripts\python.exe -m bili_describe run "D:\教程\材质.mp4" --captions "D:\教程\材质.srt" --no-ai

# 课程自然排序，先处理前两课
.\.venv\Scripts\python.exe -m bili_describe course "D:\课程" --limit 2 --mode both
```

`--asr visual` 即使视频有音轨也跳过语音识别，适合背景音乐。无音轨且无字幕的 `auto` 会退回纯画面；普通 `auto` 不判断音轨是音乐还是语言，只有配乐时请显式使用 `visual`。

纯画面默认每3秒抽帧，其他教程详细版12秒、粗略版45秒；`--frame-interval` 可设0.5–60秒。快速演示可从1–2秒和30秒窗口试起。更密抽帧会增加视觉输入与费用，仍不保证捕捉所有动作，未捕获的操作必须保留未知。

`both` 保留所有详细窗口和步骤，再导出默认入口。`--source-url` 可加入原视频 URL；`--context` 提供背景资料，但不能作为视频证据。

## 输出怎么读

| 文件 | 用途 |
|---|---|
| `summary.md` | **默认复现入口**：目标、环境、关键图、参数/连线、建议顺序、疑点 |
| `tutorial.md` | 完整时间过程，保留试错/中间状态，不是最终搭建清单 |
| `evidence.md` | 按证据 ID 回查原始转写与截图 |
| `detailed.json` / `rough.json` | 原字段保留；新增 `reproduction` 及原候选 `reproduction_observations` |
| `frames/`、`crops/` | 来源截图与局部复核裁切 |
| `transcript.json`、`transcripts/` | 当前转写及来源切换前留存的旧转写；纯画面模式无口述证据 |
| `analysis/`、`cache/` | 断点窗口和请求缓存，只在本地保存 |
| `status.json`、`usage.jsonl`、`billing.jsonl` | 运行状态、接口用量、额度提示，不是完整人民币账单 |

标记分为 `画面确认`、`字幕／口述确认`、`推测／未知`。同类节点保留独立 ID，参数写明实例归属。较早读数未复核时注明后续未知，颜色保留原通道和读数，不自动换算或填建议值。

接口检查仅覆盖 **Blender 4.0 部分常用节点显示名**。它能排除部分不存在的端口，不能证明模型看对了端点或视觉效果已匹配。其他版本/未知节点组标注未覆盖；非 Blender 模式不声称通过 Blender 接口验证。

旧任务可离线重新排版；没有复现规格的旧 JSON 仍用原概览格式：

```powershell
.\.venv\Scripts\python.exe -m bili_describe render "runs\任务目录" --mode detailed

# 人工回查后导入有来源的复现规格；不调用云端
.\.venv\Scripts\python.exe -m bili_describe render "runs\任务目录" --mode detailed --reproduction-spec "review.json"
```

## 费用、断点与数据

- 重跑同一输入复用有效缓存；`--refresh` 可能重新计费。
- `--max-calls 160` 是请求数上限，含重试、整套课程共用，**不是金额/token上限**。密集抽帧还会增大每个请求。
- `.env`、私有视频、`test/`、`result/` 和 `runs/` 不提交。朋友 clone 后没有你的课程、截图、缓存或密钥。
- 免费限定需要按 [额度说明](docs/QUOTA.md) 登记 `quota.local.json`，使用 `--billing-policy free-only` 并在控制台核实“用完即停”。本地快照不是实时余额。
- 不自动执行模型生成的 Python。后台 Blender 练习入口仅支持经校验的基础几何体规格，不能据任意教程自动还原完整工程。

## 其他功能与开发

`--profile narrative` 用于案件/剧情整理，独立输出 `narrative-summary.md` 和 `narrative.md`。可选 OCR 与下载依赖分别用 `pip install -e ".[ocr]"`、`pip install -e ".[download]"` 安装，基础流程不需要。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m bili_describe demo
```

测试用合成数据和模拟响应，不调用收费接口。冰材质人工回查样例可用 `python examples/ice_review.py --source "解压包\result"` 重建，写入本地 `result/ice-reviewed`。它不是新模型重新识别或 Blender 实操验证。

详见 [可靠性与回归](docs/RELIABILITY.md)、[架构](docs/DESIGN.md)、[ECS 私人部署讨论](docs/DEPLOYMENT.md)。许可证沿用远程仓库 GPL-3.0，见 [LICENSE](LICENSE)。
