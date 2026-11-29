# 给 SSH 部署 agent 的上线交接

仓库：https://github.com/visnz/video_describe ，分支 main，应用版本0.6.0。开发端已完成代码和本地登录验证；这份交接不表示已在ECS部署。详细行为见 [FRIENDS.md](FRIENDS.md)。

## 环境与升级

ECS已有Ubuntu、Python3.12、FFmpeg和Nginx；项目 `/home/visn/apps/video-describe`，虚拟环境 `.venv`，目标后端 `127.0.0.1:8000`。请先检查当前systemd服务名、运行进程和任务状态；没有正在处理的视频时，再停止旧Web及worker，保留整个私有web-data和现有.env，不覆盖密钥或历史数据库。

```bash
cd /home/visn/apps/video-describe
git status --short
# 有服务器本地改动先检查保留，不要reset --hard或盲目覆盖.env。
git pull --ff-only
git rev-parse HEAD
.venv/bin/python -m pip install -e '.[web]'
.venv/bin/python -m bili_describe --version
```

不要将Windows的“重启本地服务.cmd”或scripts/restart_local.py用于ECS。

## 导入已有的三个账号

站主会私下提供本地 `web-data/friend-users.json`。它只含账号标识和哈希，仍作为私密文件处理。把它放到服务器私有web-data目录；不要再次运行users generate，否则生成的是另外一批登录代码。无需传friend-codes.txt明文文件。

```bash
mkdir -p web-data
chmod 700 web-data
chmod 600 web-data/friend-users.json
.venv/bin/python -m bili_describe users import --file web-data/friend-users.json
.venv/bin/python -m bili_describe users list
```

应存在：安比-9c075c每天2条、妮可-4c223b每天5条、比利-939074个人不限。公开短编号不是密码；朋友输入原有完整“角色名-20位随机字符”。三个账号均为普通用户，管理员继续使用独立管理员口令。已有相同ID再次导入不会覆盖停用状态或修改过的额度，请核对后按站主要求调整。

## 环境配置

保留服务器现有百炼Key及WEB_ADMIN_PASSWORD_HASH；管理员哈希若尚未配置，用hash-password命令交互生成，不打印/提交明文。确认systemd的EnvironmentFile与应用.env没有冲突：进程环境优先，不能只改.env而保留旧环境的72小时值。

```dotenv
WEB_DATA_DIR=/home/visn/apps/video-describe/web-data
WEB_ALLOW_SHARED_PASSWORD=0
WEB_ALLOW_UPLOAD=0
WEB_RETENTION_HOURS=24
WEB_DOWNLOAD_CACHE_HOURS=24
WEB_SESSION_HOURS=48
WEB_MAX_PER_SESSION=1
WEB_USER_DAILY_LIMIT=2
WEB_GLOBAL_DAILY_LIMIT=10
WEB_TRUST_PROXY=1
```

HTTPS配置好后设WEB_SECURE_COOKIE=1；临时纯HTTP测试需为0。登录代码应通过HTTPS分发使用。Nginx覆盖转发头，8000只绑定本地；不要把web-data设为Nginx的root/alias。

## 启动及Nginx

两个独立服务的实际命令（工作目录均为项目目录）：

```bash
.venv/bin/python -m bili_describe serve --host 127.0.0.1 --port 8000
.venv/bin/python -m bili_describe worker
```

请用现有systemd服务常驻运行，核对User/Group、WorkingDirectory、EnvironmentFile、ExecStart及可写目录。deploy/中的服务模板默认使用/opt路径和专用用户，不能原样覆盖当前/home/visn配置；ProtectHome不可阻止读取项目。保持全局只有一个worker。机器为2vCPU/1.6GiB，保留模板的线程和资源限制思路，按现有服务实际路径适配。

Nginx复用现有站点/域名，配置HTTPS及HTTP跳转。合并deploy/nginx.conf.example里的http层map/限速zone和server/location规则，勿重复定义。上传/api/upload直接403；提交限速仅用于POST，不要把正常GET轮询限制成每分钟6次。代理片段见deploy/video-describe-proxy.conf。先nginx -t，成功后再重载。

## 需要明确告知使用者的规则

- 视频下载缓存24小时，命中不续期；任务结束后24小时删除整个任务目录，包括报告、ZIP、截图、转写、音轨、原始模型缓存和日志。worker正常运行才能物理清理，停机后恢复会补清；过期结果接口仍拒绝访问。
- 使用记录保留在SQLite：用户编号、视频标题/链接、时间、状态及可获取的请求数/Token。页面/API不显示IP；Nginx访问日志由部署端管理。
- 凭证从成功登录起48小时有效，轮询/刷新不续期。升级后旧Cookie需要重新登录；账号及任务归属不丢失。
- 每代码最多1个活跃任务，全站同时处理1条、每日最多10条；个人按2/5/不限执行。北京时间00:00重置。开始处理计数，失败/处理中取消不退；排队取消释放预留。管理员网页能调额、停用代码、暂停队列。
- 次数和Token都不是金额硬上限，实际费用/额度以云控制台为准。不得将报告生成成功描述为已在Blender/SpeedTree复现验证。

## 验收与回报

```bash
curl --fail http://127.0.0.1:8000/healthz
curl --fail http://127.0.0.1:8000/readyz
.venv/bin/python -m unittest discover -s tests -v
```

healthz必须显示version=0.6.0，readyz为200；缺少版本说明可能仍在运行旧Web进程。开发端最后108项测试通过，包含合成视频/模拟百炼端到端；ECS请按实际执行结果回报，不声称已验证真实百炼调用。

通过站点域名检查：无Cookie访问主页回登录页、任务API返回401；原有完整代码能登录，公开短编号不能登录；普通用户不能访问管理员接口和他人的结果；管理员看到三档额度与使用记录；页面说明一天清理；上传403；正常状态轮询不被限速误伤。验证ZIP命名和过期规则可用合成/模拟数据，不自动调用真实云模型或重新跑用户视频；站主之后自行提交真实视频试用。

完成后回报：部署commit、应用版本、站点HTTPS地址、Web/worker实际服务名与状态、healthz/readyz结果、三个公开账号编号/额度，以及仍未验证的事项。不要回报完整登录代码、API Key、.env内容或私密哈希。

0.4.3附加验收：复现入口含阶段视觉对照与纯文字反馈约定；checkpoints.md在线需鉴权、可从summary.md打开并包含在新ZIP中。只需拉取并重启两个服务，无新增环境变量；新提示词不会自动补全旧结果缺失字段。

0.5.0新增个人电脑免登录模式serve --local / worker --local，但ECS不得加--local；ECS现有认证、账号和环境配置保持原样。该模式拒绝公网/局域网请求和反向代理，仅用于朋友自己电脑的loopback访问。

管理员后台本次升级说明见 [ADMIN.md](ADMIN.md)，请同时重启 Web 和 worker，保留现有数据库及账号。
