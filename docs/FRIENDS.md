# 私有朋友站：用户代码、额度与一天留存（0.4.2）

当前规则以本文为准。程序修改在开发端完成；ECS 的私密账号导入、环境配置和进程重启由 SSH 管理 agent 完成。本文没有执行远程部署。

0.4.2修复登录表单CSRF过期时显示原始403 JSON的问题：现在显示新表单，明确提示重新输入完整代码。代码无需重新生成。本机8766若仍是旧后台进程，三个代码即使存在数据库也无法使用；Windows桌面用户可双击工作副本里的“重启本地服务.cmd”替换已记录的旧进程。脚本只停止可确认属于该工作副本venv的PID，无法确认归属、有执行中任务或系统拒绝时立即停止，不按Python进程名批量结束。该脚本不用于Ubuntu/ECS。

0.4.1登录凭证默认从上次成功登录起48小时有效（WEB_SESSION_HOURS=48），刷新、轮询、下载不续期；到期页面回登录页、API返回401，已有后台任务继续处理。旧版本不带登录时间的Cookie也会失效，升级后管理员和朋友均需重新输入原来的口令/完整代码，不重新生成账号。用户身份与使用记录继续保留。此48小时与结果文件24小时清理是两项独立规则。

升级已有0.4.0站点只需拉取代码、确认WEB_SESSION_HOURS=48并重启Web，账号不需要重新导入；0.4.0之前仍按下方流程升级Web和worker。GET /healthz返回version，可确认实际运行进程是否已经是0.4.2；只改文件而不重启旧进程不会更新验证行为。当前ECS部署交接见 [ECS_HANDOFF.md](ECS_HANDOFF.md)。

## 三个独立用户

按本次要求建立三档：安比每天2条、妮可每天5条、比利个人每日不限。角色前缀后接20位密码学随机 Base64URL 字符串，完整代码就是密码，不另设用户名。每条代码代表同一个持久用户，在不同浏览器登录能查看同一人的历史。分享同一个代码会共用额度和历史，所以应按人分发；这三个用户不是管理员。

管理页、使用记录和 ZIP 文件名只显示“角色名＋6位公开编号”，不放完整登录代码。ZIP 下载名为 `视频标题_公开用户编号_任务短ID.zip`；服务器内部仍使用固定 result.zip，避免路径/重名问题。管理员继续用原有管理员口令，朋友共享旧口令默认关闭。

生成其他用户（仅本地，不调用云端）：

```bash
.venv/bin/python -m bili_describe users generate --names 安比 妮可 比利 --daily-limits 2 5 0 --output web-data/friend-codes.txt --export web-data/friend-users.json
.venv/bin/python -m bili_describe users list
```

本次三个代码已经生成，请复用现有私密文件，不要为部署再次生成不同代码。`friend-codes.txt`含明文，只由站主分发给朋友；`friend-users.json`仅含账号标识和哈希，私下交给 SSH 管理 agent 导入。两者均不能提交 Git、放进 ZIP、放在 Nginx 静态目录或公开上传。服务数据库不保存明文登录代码。

## 给 SSH 管理 agent 的升级步骤

在没有运行中任务时停止旧 worker 和 Web（服务名按实际部署），防止旧版本继续接受共享口令或用72小时规则清理。保留整个 web-data，不删除数据库、session.key 或历史记录。更新代码后：

```bash
cd /home/visn/apps/video-describe
git pull --ff-only
.venv/bin/python -m pip install -e '.[web]'
# 先把现有 friend-users.json 私下传到服务器 web-data 内，再执行：
chmod 700 web-data
chmod 600 web-data/friend-users.json
.venv/bin/python -m bili_describe users import --file web-data/friend-users.json
.venv/bin/python -m bili_describe users list
```

已有相同ID的用户再次导入不会恢复被停用的账号，也不会覆盖后来调整的额度。把下列设置写入现有服务器私有 .env，保留现有百炼 Key 和管理员哈希，不需要新的朋友共享口令：

```dotenv
WEB_DATA_DIR=/home/visn/apps/video-describe/web-data
WEB_ALLOW_SHARED_PASSWORD=0
WEB_ALLOW_UPLOAD=0
WEB_RETENTION_HOURS=24
WEB_DOWNLOAD_CACHE_HOURS=24
WEB_MAX_PER_SESSION=1
WEB_USER_DAILY_LIMIT=2
WEB_GLOBAL_DAILY_LIMIT=10
WEB_SESSION_HOURS=48
```

用户表里的个人额度覆盖 WEB_USER_DAILY_LIMIT。两个保留时间务必覆盖旧 .env 的72小时设置。重启两个进程：

```bash
.venv/bin/python -m bili_describe serve --host 127.0.0.1 --port 8000
# 另一个终端/独立服务
.venv/bin/python -m bili_describe worker
curl --fail http://127.0.0.1:8000/healthz
curl --fail http://127.0.0.1:8000/readyz
```

继续复用原来的 Nginx HTTPS 反代；只开放 Web 入口，8000仅监听本地。使用代码登录的凭证应在 HTTPS 站点输入。既有 systemd 服务请更新并重启，不能同时保留旧 Web/worker。没有在 ECS 上替你执行以上命令。

Nginx请合并 deploy/nginx.conf.example 中的限速配置，并先运行 nginx -t 再重载。新模板把提交限速仅用于POST（每IP每分钟6次），查询/静态访问另做每IP每秒10次和突发30次保护，登录单独限速；不要对正常每3秒的GET状态轮询套“每分钟6次”的提交限制。map/zone放在http层，按当前Nginx布局合并，不要重复定义。此处未运行服务器上的nginx -t。

## 额度与防止滥用

- 每用户最多1个排队/处理中任务；全站只处理1个视频，最多10个待处理任务。
- 个人额度为2/5/不限；全站默认每天10条。“个人不限”仍受全站保护。
- 额度每天北京时间00:00重置。提交时事务性预留，开始处理时记账；排队取消释放预留。开始后失败、取消也计一次，因为可能已调用模型。
- 换浏览器/清Cookie不能重置个人额度。账号可以在管理员网页即时调额或停用；停用后已有朋友会话也失效，尚未执行的任务会取消。运行中的任务若要止损，用队列中的取消按钮。
- 登录失败限速仍使用内存中的临时网络地址计数；应用不再采集新的任务提交IP，页面/API不返回IP。Nginx自身访问日志由服务器管理员管理。
- 每条视频仍受30分钟、256MB、120次云请求及超时限制；任务数与Token都不是人民币硬限额。本站没有实现金额计费/充值/支付；实际金额和欠费/额度保护应在云控制台核对。必要时管理员暂停队列、停用代码或停用云Key。

管理员用户表可修改额度/启停；CLI同样支持：

```bash
.venv/bin/python -m bili_describe users set 用户ID --daily-limit 5
.venv/bin/python -m bili_describe users set 用户ID --disable
.venv/bin/python -m bili_describe users set 用户ID --enable
```

## 清理与审计

源视频及下载字幕从下载完成起24小时到期，重复使用不续期，执行中保护到读取完成。任务结束后24小时清理整个任务目录：ZIP、Markdown、截图、转写、音轨、原始模型响应和日志都删除。原始输入在项目 test/ 或用户外部路径的文件不属于站点缓存，不会删除。

worker每分钟检查源视频缓存；任务目录在worker循环检查。worker停机时不会物理定时删除，恢复后补清；Web即使尚未清文件，也会拒绝读取超过24小时的结果。任务执行期间不删除正在读取的源文件。不会自动重试已计费请求。

SQLite长期保留任务ID、用户公开编号、标题/来源链接、提交/开始/结束时间、最终状态、脱敏错误以及可获取的云请求数/Token总数。文件清理后显示“文件已清理”，原来的成功/失败结果仍可查。历史旧任务缺失的用户身份或时间不猜测补齐。usage缺失、失败请求或旧版记录不完整时，显示的Token不能作为完整消费账单。访问代码的哈希与账号停用状态也继续保留。

管理员接口：GET /api/admin/users、POST /api/admin/users/<id>、GET /api/admin/usage，均需管理员会话；修改需CSRF。普通朋友看不到其他人的标题、结果或账号记录。

自动验证仅用合成视频和模拟云响应，没有为了本次账号功能调用百炼，也没有验证实际软件复现效果。
