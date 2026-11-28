# Web MVP：本地试用与部署交接

Web 与 worker 是两个独立进程。Web 收到上传或 B站链接后返回202和任务 ID，页面每3秒轮询。SQLite 持久化 FIFO；内核锁与数据库领取事务保证一个私有目录最多一个 worker、一次一个视频。下载、FFmpeg、百炼识别和 ZIP 整理全部在任务子进程执行。

## 本地启动

```powershell
python -m pip install -e ".[web]"
python -m bili_describe hash-password
```

把输出的哈希填入本机 `.env` 的 `WEB_PASSWORD_HASH`。需要管理队列时再生成一个不同口令，填写 `WEB_ADMIN_PASSWORD_HASH`。也可在服务器环境提供12字符以上的 `WEB_PASSWORD`、`WEB_ADMIN_PASSWORD`，进程只会使用其哈希校验；不把明文发到页面。管理员用管理员口令登录，会多出暂停/恢复队列按钮，可以查看和取消全部任务。

同一目录分别打开两个终端：

```powershell
# 终端一：HTTP，不处理视频
python -m bili_describe serve --host 127.0.0.1 --port 8765
# 终端二：全局串行 worker
python -m bili_describe worker
```

浏览器打开 http://127.0.0.1:8765 。两进程必须使用同一 `WEB_DATA_DIR`、同一环境配置。CLI 的 `--env-file` 要放在子命令前，例如 `python -m bili_describe --env-file server.env worker`。

## 页面与权限

0.3.1：默认 `WEB_ALLOW_UPLOAD=0`，隐藏上传入口并拒绝上传API。仅保留B站链接。若未来重新开放，需显式设置为1，并同时调整Nginx的 `/api/upload` 拒绝规则；当前不删除历史文件，也不取消既有任务。

管理员队列额外显示提交 IP、视频标题和原链接。IP来自请求对端，只有显式启用 `WEB_TRUST_PROXY=1` 才使用可信代理传来的地址；Nginx必须覆盖X-Forwarded-For，而不是相信客户端自填的头。普通朋友不获取其他人的标题/IP。旧任务没有IP记录时显示“未记录”，不作推断。IP是请求来源线索，不等于实名身份；任务过期清理时同时清除IP。

B站任务排队时先显示视频标识，worker获取元数据后更新真实标题。修复了yt-dlp下载单个视频后抛出MaxDownloadsReached被误判失败的问题；同时保留失败阶段并向页面传回具体的脱敏错误。

- 上传视频或填写单条 B站链接；选择 Blender / SpeedTree / 通用软件，勾选是否有配音。只有配乐时取消配音选项，走纯画面流程。
- 登录口令为朋友共用；任务所有权绑定当前浏览器会话。其他朋友只能看到队列状态，不能看你的标题、报告或下载；管理员可查看全部。退出/清理 Cookie 后没有账号找回机制，需要管理员协助查看历史任务。
- `summary.md`、`tutorial.md`、`evidence.md` 在网页中渲染；本地图像改为经鉴权的 URL，禁止原报告中的脚本、外站跟踪图和路径越界，图像延迟加载。
- 下载 ZIP 包含报告、结构化结果、原字节转写和 WebP 证据图，不含源视频/音轨、百炼响应缓存、日志、`.env`。内部分析仍保留原始 JPEG，以免压缩影响识别。
- WebP 默认原尺寸、quality=85，不靠降分辨率省带宽。精确读小字仍应优先核对原图；压缩比随画面变化，不承诺固定节省比例。
- 暂停只停止领取新任务；取消执行中的任务会终止该任务子进程树，已经发送的云请求可能仍计费。进程中断的任务标失败，不自动重发可能已计费的请求。
- B站使用可更新的 yt-dlp 适配器，不接收任意站点链接。不绕过登录或付费权限；平台限制时提示改用本地上传。可由管理员通过 `BILI_COOKIES_FILE` 指向服务器私有 Cookie 文件，禁止通过网页上传 Cookie。

## 资源默认值

| 环境变量 | 默认值 | 含义 |
|---|---|---|
| `WEB_ALLOW_UPLOAD` | 0 | 默认关闭视频上传，只接受B站链接 |
| `WEB_DATA_DIR` | `web-data` | SQLite、上传、内部缓存、结果、ZIP、会话密钥均在私有目录 |
| `WEB_MAX_UPLOAD_MB` | 256 | 原视频大小上限 |
| `WEB_MAX_VIDEO_SECONDS` | 1800 | 最多30分钟；最大3840×2160 |
| `WEB_MAX_PENDING` | 10 | 上传中、排队与执行任务总数 |
| `WEB_MAX_PER_SESSION` | 3 | 同一浏览器会话的活跃任务上限 |
| `WEB_MAX_CALLS` | 120 | 单任务含重试的云请求数上限，不是金额/token上限 |
| `WEB_MAX_TASK_MB` | 1024 | 单任务磁盘占用上限，worker 定期检查 |
| `WEB_TASK_TIMEOUT` | 7200 | 单任务最长2小时 |
| `WEB_RETENTION_HOURS` | 72 | 终态结果保存72小时，worker 定期清理 |
| `WEB_MIN_FREE_MB` | 512 | 上传保留的最小剩余空间 |

Web 最大请求体、Waitress 连接数、登录重试和提交队列均有限制。Ubuntu 服务样例给 Web 256M、worker 896M 内存上限，FFmpeg/OMP 单线程；worker CPUQuota=150%。这些是2 vCPU、1.6 GiB机器的初始限制，不代表已在该规格机器实测；OOM 会使该任务失败，必要时缩短视频或调低输入密度。

## Ubuntu + Nginx / Apache

1. 安装 Python 3.11+、venv、FFmpeg；clone 到 `/opt/video_describe`，在虚拟环境 `pip install -e ".[web]"`。
2. 建立专用用户 `video-describe` 和私有目录 `/var/lib/video-describe`，目录权限700。把环境配置放 `/etc/video-describe.env`，只允许管理员和服务用户读取。`DASHSCOPE_API_KEY` 由这个服务器环境提供。
3. 配置 `WEB_DATA_DIR=/var/lib/video-describe`，口令哈希，以及正式 HTTPS 使用的 `WEB_SECURE_COOKIE=1`。本地 HTTP 试用保持0。
4. 复制 `deploy/video-describe-*.service` 到 systemd，核对路径后启动两个服务。它们只写私有目录，不对公网绑定业务端口。
5. 由管理员合并 `deploy/nginx.conf.example`；共享代理片段放到示例对应路径。配置域名、HTTPS证书与 HTTP→HTTPS 跳转。`WEB_TRUST_PROXY=1` 仅在后端只允许可信本地代理访问时开启；代理需覆盖 X-Forwarded-For / Proto。
6. Apache 同样反代到 `http://127.0.0.1:8765/`，保留 Cookie、限制请求体、配置 HTTPS 和请求限速。**不要把 WEB_DATA_DIR 设为网站 root/alias/静态目录**。不需要为长处理任务拉长 HTTP 请求超时：提交和查询是短请求。

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now video-describe-web video-describe-worker
curl --fail http://127.0.0.1:8765/healthz
curl --fail http://127.0.0.1:8765/readyz
```

`/healthz` 检查 Web/数据库，返回 worker 是否在线；`/readyz` 在30秒内没有 worker 心跳时返回503。健康接口不返回任务、路径或密钥。可通过 systemd 停 worker 紧急止损，必要时撤销独立百炼 Key；撤销不能追回已发生费用。

## 验证范围

0.3.2 修复末尾抽帧：媒体时长优先取视频轨而非包含音频尾部的容器时长；旧任务重新准备时刷新时长。可选末态图遇到无帧时最多回退2秒，并保留实际取图时间和提示；仍失败时使用已保存的最近截图并标注末态待确认，不把较早截图冒充请求时刻。真正的解码器错误仍报错。新增真实合成视频（1秒画面、3秒音频）的回归测试。

运行 `python -m unittest discover -s tests -v`（安装 Web 依赖后）和 `python -m bili_describe demo`。

端到端测试上传真实 FFmpeg 生成的合成视频，模拟百炼返回，经过现有管线保留全部三步和原始转写，再生成 WebP 与 ZIP，验证登录、私有报告/图像访问及下载内容；同时测试 FIFO、并发领取、双 worker 锁、残留任务锁、暂停、取消权限、队列/文件上限、CSRF、XSS、路径越界和登录限速。

这不代表真实 B站下载、百炼计费权限、软件复刻或 Ubuntu 小内存主机已经验证。真实视频识别仍取决于画面质量、模型权限和平台限制。
