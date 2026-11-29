# 给部署 Agent 的本地上手指南（0.5.0）

目标：在朋友自己的电脑上部署 video_describe，让朋友打开本机网页、上传教程或提交B站链接，得到报告和ZIP。**本地模式不需要用户代码，也不需要服务器管理员口令**；调用模型仍需朋友自己的阿里云百炼API Key。

本文优先提供Windows操作，后附macOS/Linux命令。不要照抄作者的Windows用户名、私密文件、账号、API Key或既有调试进程信息。仓库：https://github.com/visnz/video_describe 。

## 0. 用户可以直接发给 Agent 的任务

```text
请按仓库 docs/LOCAL_AGENT.md 在我的电脑部署 video_describe 本地版。
先检查Git、Python、FFmpeg/ffprobe，建立独立venv并安装Web依赖；使用serve --local和worker --local，不配置用户代码，不开放局域网或公网。
先跑doctor、合成视频demo和模拟云响应测试，不擅自进行可能收费的API测试。
百炼Key由我自行申请并私下写入.env，不在聊天、日志、命令回显或Git中暴露；需要我操作控制台时给出具体页面和下一步。
完成后告诉我本机网址、如何启动/停止、数据存放和清理规则，以及还有哪些没有验证。
```

Agent应持续完成能独立做的部分；仅在缺少用户偏好、系统权限、控制台登录或真实API测试授权时交回对应一步，不把整份教程重新丢给用户照着做。

## 1. 先检查，不重复安装或覆盖

问清或检查：操作系统、期望项目目录、是否已有Python/Git/FFmpeg、是否已clone、是否有旧Web/worker、8765端口是否被其他服务占用。已有仓库先看git status，保留改动；已有.env不覆盖，已有数据不删除。

必须准备：

| 前置程序 | 用途 | 如何确认 |
|---|---|---|
| Git | 下载及更新代码 | git --version |
| Python 3.11+ | 运行程序；优先沿用已装的3.12/3.13 | python --version 或 py -3.13 --version |
| venv / pip | 隔离安装依赖 | 创建venv后用其Python运行pip |
| FFmpeg及ffprobe | 读取时长、音轨、截图、合成测试 | ffmpeg -version；ffprobe -version |
| 浏览器 | 打开127.0.0.1网页 | 系统已有浏览器即可 |

不需要Node.js、Docker、Nginx、Blender或SpeedTree即可做视频提炼；这些3D软件仅在用户另行复刻教程时需要。OCR不是默认必需项，先不安装体积较大的可选OCR包。视频处理在本机，视觉/语音模型通过API调用；“本地部署”不是“全离线AI”。

官方安装入口：[Git](https://git-scm.com/downloads)、[Python](https://www.python.org/downloads/)、[Windows Python](https://www.python.org/downloads/windows/)、[FFmpeg](https://ffmpeg.org/download.html)。FFmpeg官网提供源码并链接Windows预编译版本，不能把源码压缩包当exe直接运行。

## 2. Windows：安装缺少的前置程序

PowerShell中按需执行，已存在的不必重装：

```powershell
git --version
python --version
ffmpeg -version
ffprobe -version
```

有winget时可用：

```powershell
winget install --id Git.Git -e
winget install --id Python.Python.3.13 -e
winget install --id Gyan.FFmpeg -e
```

若安装器需要管理员操作或确认，说明具体程序后让用户完成。安装后重新打开终端，再检查PATH。没有winget则从上面的官方入口安装；FFmpeg可从官网指向的Windows构建解压，把包含ffmpeg.exe和ffprobe.exe的bin目录加入当前用户PATH。

Python安装后若python指向Microsoft Store别名或错误版本，用py -3.13等已存在的解释器明确创建venv。不要为激活venv而修改系统执行策略，直接调用venv内的python.exe即可。

## 3. Clone并安装Python依赖

下列以用户选择的D:\Projects为例，Agent应换成用户实际目录；不要照抄到不存在或不可写的位置：

```powershell
Set-Location D:\Projects
git clone https://github.com/visnz/video_describe.git
Set-Location video_describe
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[web]"
.\.venv\Scripts\python.exe -m bili_describe --version
```

已有合适Python时可用python -m venv .venv；已存在可用venv不重建。Web依赖包含Flask、Waitress、Markdown、bleach和yt-dlp，由pip安装，不需要用户逐个找安装包。不要执行系统级pip覆盖用户其他项目。

## 4. 零API调用自检

```powershell
.\.venv\Scripts\python.exe -m bili_describe doctor
.\.venv\Scripts\python.exe -m bili_describe demo
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

- doctor检查本机程序及是否有Key，不验证Key权限或模型余额。未填Key时api_key_configured=false属于预期，不能据此宣称已连通云端。
- demo合成短视频、字幕、截图和报告；不调用百炼，不验证真实教程识别效果。
- 自动测试使用合成输入和模拟响应，包含本地免登录上传→串行处理→报告→WebP ZIP的端到端验证。可跳过的平台测试以实际输出为准，不编造通过数量。
- 确认演示产物含summary.md、tutorial.md、evidence.md和checkpoints.md，图像路径可定位、原始转写保留。

前置自检失败先修环境；不要用真实长视频反复试模型。

## 5. 引导朋友申请自己的百炼Key

Agent先提供[官方API Key指南](https://help.aliyun.com/zh/model-studio/get-api-key)，让用户自行登录控制台并按提示完成开通。在目标地域的API Key页面创建Key，选择自己的账号和业务空间；地域的Key、接入域名和模型列表需要匹配。新Key创建后应立即私下保存完整值。控制台个人认证/协议等操作由用户完成。

可这样提示用户：

> 请打开上面的阿里云官方指南，在你自己的百炼控制台创建模型API Key。创建后不要发给我，稍后在本机.env中填写。请告诉我你选择的地域，以及控制台可调用的视觉模型名称；不需要提供任何密钥字符。

本项目使用通用模型API；阿里云AccessKey ID/Secret不是这里要填的Key。订阅套餐/Token Plan专用Key须单独确认其能力与端点，不应直接套用默认配置。不要借用作者服务器的Key，也不需要作者提供朋友登录代码。

## 6. 创建本地配置，由用户私下填Key

仅当.env不存在时复制模板：

```powershell
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath local.env.example -Destination .env }
notepad .env
```

用户自己填写DASHSCOPE_API_KEY。不要要求用户把Key贴进聊天，也不要用echo打印、截图、提交.env。若已有.env，Agent只修改需要的非敏感字段，不读取/回显无关凭证。

核心配置如下，模型名需以用户自己的地域/空间权限为准：

```dotenv
DASHSCOPE_API_KEY=用户在本机自行填写
DASHSCOPE_HOST=https://dashscope.aliyuncs.com
ASR_MODEL=qwen-audio-3.1-asr-flash
VISION_MODEL=qwen4-max
WRITER_MODEL=qwen4-max
BILLING_POLICY=warn
WEB_DATA_DIR=local-data
WEB_ALLOW_UPLOAD=1
WEB_RETENTION_HOURS=24
WEB_DOWNLOAD_CACHE_HOURS=24
WEB_MAX_CALLS=120
```

这些模型ID只是项目默认值，不保证朋友账户可用或免费。VISION_MODEL必须支持图像输入；只需要纯画面教程时可先不使用语音模型，但仍应选对视觉模型。WRITER_MODEL用于相关文本请求。

DASHSCOPE_HOST是本项目自己的域名配置，**只填HTTPS域名**，不能把官方完整Base URL里的/compatible-mode/v1等路径一起填进去；程序自行追加接口路径。北京默认值见模板；其他地域从控制台/官方文档核对，不凭Key字符串猜地域。不要改成OpenAI产品的Key或无关服务地址。

BILLING_POLICY=warn会提示可能计费但不会替用户阻止所有收费调用；免费额度快照不是实时余额，没有快照也能提示未知。free-only仅适合自行正确维护quota.local.json的用户，不能拿作者的额度登记当自己的额度。实际权限、可用模型、费用与限额由用户控制台核对，本指南不承诺免费。

填完后Agent只需运行doctor确认api_key_configured=true，不展示Key值。若环境变量已有同名配置，它优先于.env；排错时仅报告变量是否存在，不打印值。

## 7. 启动本地免登录网页与独立worker

在同一个仓库目录打开两个终端，使用同一份.env和同一个WEB_DATA_DIR。

终端A：

```powershell
.\.venv\Scripts\python.exe -m bili_describe serve --local --host 127.0.0.1 --port 8765
```

终端B：

```powershell
.\.venv\Scripts\python.exe -m bili_describe worker --local
```

浏览器打开 **http://127.0.0.1:8765/**，应直接显示“本地免登录”，没有用户代码步骤。启动本地页面本身不会触发云端模型调用。

如用自定义配置文件，全局--env-file必须放在serve/worker之前，而且两个进程使用同一文件：

```powershell
.\.venv\Scripts\python.exe -m bili_describe --env-file .env.local serve --local --port 8765
.\.venv\Scripts\python.exe -m bili_describe --env-file .env.local worker --local
```

本地模式默认支持上传和B站链接，个人/全站每日账号额度不适用；仍串行处理并保留文件大小、时长、每任务云请求数和超时限制。同一用户最多1个活跃任务。模板目录为local-data，默认24小时清理结果和缓存，使用记录保留；要长期保存请把下载的ZIP放在local-data之外。

如果误用仓库原始.env.example，其中WEB_ALLOW_UPLOAD=0会继续关闭上传、WEB_DATA_DIR=web-data会改变目录；按本文设置，不要让Web和worker各读不同配置。

本地免登录模式只允许loopback绑定/请求，不使用反向代理，也不是局域网分享模式；不要把--host改成0.0.0.0、不要放进ECS启动命令或Nginx反代。想给其他电脑用时改用有认证的服务器部署，见ECS_HANDOFF.md。

## 8. 验收网页与第一次使用

```powershell
Invoke-RestMethod http://127.0.0.1:8765/healthz
Invoke-RestMethod http://127.0.0.1:8765/readyz
```

healthz应显示当前代码版本；readyz成功说明worker在线，不代表模型权限已验证。Web启动了但readyz返回503时，先检查worker终端与WEB_DATA_DIR，不能重复启动多个worker。

首次真实测试应先征得用户对云端调用的明确同意，说明它可能产生费用。推荐用户选一个约15秒、有可辨界面的短片，先用generic/纯画面小样，限制请求数，不直接跑整套长教程。示例（路径换成用户的样片）：

```powershell
.\.venv\Scripts\python.exe -m bili_describe plan "D:\Tutorials\sample.mp4"
# 用户同意真实API调用后再执行：
.\.venv\Scripts\python.exe -m bili_describe run "D:\Tutorials\sample.mp4" --software generic --asr visual --mode both --window 15 --frame-interval 3 --max-calls 3
```

成功后再让用户从网页提交自己的教程：

1. 选择上传文件，或输入单条B站链接；本地文件直接上传，不必先发布到B站。
2. 软件选Blender、SpeedTree或通用；只有配乐/无配音时取消“有配音讲解”。
3. 提交后查看任务ID与进度；worker一次处理1条，浏览器可关闭。
4. 完成后先读summary.md的复刻约定，再按checkpoints.md逐阶段看图；tutorial.md是完整步骤，evidence.md是原始证据。
5. 下载ZIP保存到自己的长期目录。ZIP包含报告和WebP图，不包含源视频、API Key或原始模型缓存。未知数值和遮挡拓扑仍需回看，不把整理成功当成软件复现成功。

让Agent执行复刻时，先确认教程核心目标、验收对象、必要依赖及可简化的辅助内容；可有多个或随阶段变化的重点，不按领域固定分类。不要自动复制画面中的所有资产和环境；也不能省略影响核心结果的条件。范围不清或需要显著额外投入时，先问用户取舍，再做对应细节。

有声教程的ASR权限与视觉权限可能分别出问题，纯画面小样成功不等于语音也已验证。B站受平台权限、网络等影响；下载失败时本地版可直接上传用户已有且有权使用的文件，不要绕过付费或登录限制。

## 9. 日常启动、停止和升级

- 启动：回到仓库根目录，重复终端A/B两条命令，不必重新安装依赖或申请Key。
- 停止：空闲时分别在Web、worker终端按Ctrl+C。运行中停worker可能让任务失败，不会自动重跑已计费请求。
- 日志：终端输出及local-data/tasks/<任务ID>/worker.log；反馈前脱敏，不打包.env、私有视频或完整缓存目录。
- 更新：先等任务结束，停两个进程，git status确认改动，git pull --ff-only，再用venv运行pip install -e ".[web]"，重新启动二者。保留.env和local-data。
- 不要按python进程名批量结束程序；端口冲突时确认目标进程归属，或仅为Web选另一个本机端口（浏览器地址随之改，worker不需要端口）。
- 仓库里的“重启本地服务.cmd”针对作者早期带账号的调试环境，依赖作者机器上的私有进程信息，不是新朋友的首次安装入口。朋友以本指南两条--local命令为准。

## 10. 常见故障：Agent按顺序排查

| 现象 | 优先检查 | 不要这样做 |
|---|---|---|
| 找不到python/git/ffmpeg | 安装是否完成、终端是否重开、PATH、明确venv解释器 | 反复跑长视频 |
| No module named flask/markdown等 | 是否安装了.[web]、启动的是不是venv的Python | 在全局Python乱装包 |
| 页面仍要用户代码 | 是否忘了serve --local、访问的端口是否仍是旧进程 | 申请作者的朋友代码 |
| 本地页面403 | 使用127.0.0.1/localhost，确认非代理访问；新页面重新取CSRF | 关闭CSRF或改公网绑定 |
| Worker离线/readyz 503 | worker --local是否运行、两个目录/配置是否一致 | 开多个worker碰运气 |
| 已有worker占用队列 | 确认自己已有的进程，空闲时停止后重启 | 删除锁文件或绕过串行限制 |
| api_key_configured=false | 用户是否保存.env、当前工作目录/--env-file是否正确 | 把Key贴进聊天给Agent检查 |
| 401/403/404模型请求错误 | 用户自己核对Key、地域、HOST、模型ID和权限 | 连续收费重试或打印Key |
| 无可用免费模型 | 是否误设free-only、额度登记是否属于自己 | 把作者额度当自己额度 |
| B站下载失败 | 看脱敏错误，核对网络/访问权限，必要时上传已有文件 | 默认重跑整套模型分析 |
| 端口拒绝/占用 | 端口、系统权限、旧进程归属，换端口需同步浏览器 | 隐瞒服务未真正启动 |
| 浏览器下载旧文件/图404 | 是否已24小时到期，Web是否重启到新版 | 宣称文件永久保留 |

## 11. Agent完成后必须交代什么

给用户简短回报：项目实际目录、当前版本/commit、浏览器地址、两条启动命令、停止方式、数据目录与24小时留存、Key由用户自行保管。分清“doctor通过”“合成/模拟测试通过”“用户授权的真实视觉/语音调用通过”和“软件复刻验证”；没做的明确写没做。

如果还有阻塞，给出具体错误与下一步。例如“FFmpeg未进入PATH”或“等待你在.env保存自己的Key”，不要用“部署完成”概括尚未启动的服务。

## 12. macOS / Ubuntu命令替换

macOS已有Homebrew时按需安装git、python@3.13、ffmpeg；没有Homebrew则先从其官方安装说明处理，不让Agent盲跑来源不明的脚本。Ubuntu可按需执行：

```bash
sudo apt update
sudo apt install git python3 python3-venv python3-pip ffmpeg
python3 --version  # 必须>=3.11，不满足时先选合适解释器
```

仓库与venv：

```bash
git clone https://github.com/visnz/video_describe.git
cd video_describe
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[web]'
.venv/bin/python -m bili_describe doctor
.venv/bin/python -m bili_describe demo
.venv/bin/python -m unittest discover -s tests -v
# 仅在.env不存在时复制模板；已有文件不覆盖
test -e .env || cp local.env.example .env
# 用户用本机编辑器自行填写Key后：
.venv/bin/python -m bili_describe serve --local --host 127.0.0.1 --port 8765
# 另一个终端，同一仓库/配置：
.venv/bin/python -m bili_describe worker --local
```

此处是有本机浏览器的桌面使用方式，不是ECS公网部署。只有SSH且没有桌面的机器应使用服务器部署文档；不要为了让远端浏览器连上而开放免登录模式。

资料依据：本项目README、CLI与测试；百炼账号/Key步骤参照上面的官方指南，Python和FFmpeg安装入口参照官方站点。平台界面和模型权限会变化，Agent应按用户当前控制台核对，不承诺默认模型永久可用。
