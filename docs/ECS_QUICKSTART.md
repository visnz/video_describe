# 当前 ECS 路径交接

当前0.4.0使用独立用户代码，不显示任务IP；视频/报告/截图/ZIP仅保留24小时，使用记录继续保留。账号导入、三档额度与升级命令以 [朋友站升级说明](FRIENDS.md) 为准。旧共享口令默认关闭，管理员口令保持独立。

目标：Ubuntu，Python3.12与FFmpeg已安装，项目位于 `/home/visn/apps/video-describe`。应用后端只监听 `127.0.0.1:8000`，Nginx负责80/HTTPS入口。本说明没有执行远程部署。

## 更新与配置

```bash
cd /home/visn/apps/video-describe
git pull --ff-only
.venv/bin/python -m pip install -e '.[web]'
mkdir -p web-data
chmod 700 web-data
.venv/bin/python -m bili_describe hash-password
```

保留现有服务器 API Key 配置，把管理员口令哈希和以下设置填入 `.env`（只给服务器用户读权限）。朋友使用私下导入的独立用户代码。应用自行读取 `.env`，不需要在 shell 中 source：

```dotenv
WEB_DATA_DIR=/home/visn/apps/video-describe/web-data
# 朋友用户通过 users import 导入，不设置共享口令
WEB_ADMIN_PASSWORD_HASH=填入管理员口令哈希
WEB_SECURE_COOKIE=0
WEB_TRUST_PROXY=1
WEB_ALLOW_UPLOAD=0
WEB_DOWNLOAD_CACHE_HOURS=24
```

百炼 `DASHSCOPE_API_KEY` 等由现有服务器环境或这份私有 `.env` 提供，不写进代码，不发送到前端。HTTP阶段 Cookie Secure=0；Nginx配置好HTTPS后改成1并重启Web。

## 两个独立进程

Web：

```bash
cd /home/visn/apps/video-describe
.venv/bin/python -m bili_describe serve --host 127.0.0.1 --port 8000
```

Worker（另一个终端，同一目录、同一环境）：

```bash
cd /home/visn/apps/video-describe
.venv/bin/python -m bili_describe worker
```

常驻运行可以用systemd。`deploy/`的服务模板默认是专用用户和 `/opt` 路径，**不能原样套在当前 `/home/visn` 安装上**：管理员应修改 User/Group、WorkingDirectory、EnvironmentFile、ExecStart与ReadWritePaths，并让ProtectHome允许读取当前项目。私有读写目录仅开放 `web-data`。两服务不能各自配置不同的WEB_DATA_DIR。

更新到0.3.3后重启Web与worker。源视频下载缓存24小时，命中不续期；worker每分钟检查到期文件，执行中保护到读完再删。报告与ZIP默认保留24小时。worker停止期间不会自动清理，恢复后继续。

## Nginx接入

上游：`http://127.0.0.1:8000`。代理 `/` 即可，无需为处理视频建立长连接。上传上限默认256MB，Nginx `client_max_body_size 256m`。保留Cookie、Host，并覆盖 `X-Forwarded-For`、`X-Forwarded-Proto`；后端8000不要对公网开放。域名/HTTPS由服务器管理员配置。

视频上传当前关闭。Nginx增加 `location = /api/upload { return 403; }` 可在读取大请求体之前直接拒绝；不要只隐藏前端按钮。其他链接提交与报告查询仍照常代理。

`WEB_DATA_DIR`不能作为Nginx的root/alias。报告、图片和ZIP必须经Python鉴权路由访问。

## 健康与任务接口

```bash
curl --fail http://127.0.0.1:8000/healthz
curl --fail http://127.0.0.1:8000/readyz
```

- `GET /healthz`：Web/数据库健康，包含 `worker_alive`。
- `GET /readyz`：worker30秒内心跳在线返回200，否则503。
- `POST /api/upload`：默认关闭，返回403；当前前端不显示上传入口。
- `POST /api/tasks`：提交单条B站链接JSON。
- 提交成功返回HTTP202和 `{ "id": "任务ID", "state": "queued" }`。
- `GET /api/tasks/<id>`：登录后查询 `state`、`phase`、`error`、可浏览文档列表。页面每3秒轮询，无伪造的百分比。
- `GET /tasks/<id>/view/summary.md`：复现入口；另支持tutorial.md和evidence.md。
- `GET /api/tasks/<id>/download`：登录鉴权后下载ZIP。

除健康/登录/静态资源外均需有效会话，修改请求还需CSRF token。普通朋友只访问当前会话的任务，管理员可以管理全部任务。worker全局一次一个视频；Web进程本身绝不执行提炼。
