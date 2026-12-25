# Linux 部署与后台运行（默认）

需要 Linux、Bash、Rust 1.88+、Cargo、C 编译工具链和 Python 3.10+。Rust 构建会编译随项目依赖提供的 SQLite。服务管理、旧库转换和部分业务功能使用 Python 标准库。无需安装 pip 或 npm 依赖。将仓库放在固定的本机目录，运行账号需有数据目录写入权限。

在仓库根目录运行 `cargo build --release --locked`。首次构建需要下载依赖，已缓存依赖时可加 `--offline`。脚本在可执行文件缺失或源文件更新时自动构建。启动失败会报告原因，避免意外切换运行程序。具体范围见 [Rust 后端](RUST.md)。

## 双机部署

需要第二台服务器时，使用[双机主备部署与故障恢复](HA.md)。两端部署同一版本，主机独占写入，备机定时从主机拉取一致性快照。主备启用后统一用 systemd 管理，禁止单机启动脚本或灰度提升和回滚覆盖正式库。

## 单机日常运行

从任意目录调用脚本均可，脚本会自动定位项目目录。默认启动成功并通过健康检查后返回终端，服务使用独立会话、断开的标准输入和文件日志，退出 SSH 或关闭终端后继续运行。

```bash
bash start_server.sh                         # 正式后台服务，127.0.0.1:8000
bash deployment_status.sh                   # 正式、灰度、开发三种状态
bash restart_server.sh                      # 重启正式服务
bash stop_server.sh                         # 停止正式服务
bash deploy.sh migrate                      # 仅迁移数据库
bash start_server.sh --host 0.0.0.0 --port 8080
bash stop_server.sh
bash start_hot_server.sh                    # 开发热更新，同样后台运行
bash deploy.sh stop --env dev
```

自定义端口启动的服务在重启时应再次传入同样的 `--host` / `--port`。开发与正式服务默认共用 8000，不能同时启动。脚本使用进程启动时间核对 PID，避免误杀重用 PID 的其他程序；重复启动同一环境不会创建第二个实例。若端口被其他程序占用，启动会明确报错。

默认数据库为 `data/weekly_team.db`；日志与进程记录在 `data/deploy/runtime/{production,gray,dev}.{log,json}`。查看日志：

```bash
tail -f data/deploy/runtime/production.log
```

可设置 `TEAM_LOOP_PYTHON` 指定 Python 路径，`TEAM_LOOP_DATA_DIR` 指定本机数据目录，`TEAM_LOOP_DB_PATH` 指定正式数据库。灰度数据库始终独立位于数据目录下 `deploy/gray/weekly_team_gray.db`，不会沿用正式数据库路径。数据、日志、发布快照和备份均不得提交到 Git。

## HTTPS 与反向代理

正式模式默认允许 HTTP 登录、SSO 回调和写操作，不再强制 HTTPS。Nginx 终止 TLS 后代理至 `127.0.0.1:8000`，发送 `Host`、`X-Forwarded-Proto`、`X-Forwarded-For`，启动正式服务时设置 `TEAM_LOOP_TRUST_PROXY=1`。不要将后台端口直接暴露到公网。SSO 回调可使用 HTTP，例如 `http://你的域名/api/sso/callback`，须与身份平台登记地址和系统配置完全一致。

```bash
TEAM_LOOP_TRUST_PROXY=1 bash start_server.sh
```

本机开发用 `start_hot_server.sh`。`TEAM_LOOP_REQUIRE_HTTPS=0` 允许 HTTP（默认），设为 `1` 可显式启用 HTTPS 限制；已有服务若设置为 `1`，需改为 `0` 后重启。

生成 Linux Nginx `conf.d` 配置（不覆盖或重启已运行的 Nginx）：

```bash
bash scripts/nginx_proxy.sh render --domain meeting.example.com --certificate /etc/ssl/team-loop/fullchain.pem --key /etc/ssl/team-loop/privkey.pem
sudo cp data/deploy/nginx/team-loop.conf /etc/nginx/conf.d/team-loop.conf
sudo bash scripts/nginx_proxy.sh test
sudo bash scripts/nginx_proxy.sh reload
```

HTTPS 模式由管理员提供证书与密钥，脚本只引用路径。受控内网使用 `bash scripts/nginx_proxy.sh render --http-only --domain meeting.example.com`，配合 `TEAM_LOOP_REQUIRE_HTTPS=0`。两种模式都覆盖外部转发地址，禁用代理重试，后端不可达时返回 503。直接接收客户端流量时信任 TCP 对端，额外代理层请按[部署手册](HA.md)配置可信来源。

## 灰度、提升与回滚

```bash
bash deploy.sh migrate
bash deploy_gray.sh                          # 复制源代码和正式数据库到独立灰度环境，后台运行8001
python3 scripts/safety_feature_test.py --base-url http://127.0.0.1:8001 --database data/deploy/gray/weekly_team_gray.db
bash deploy.sh stop --env gray
# 完成灰度验证，确认正式用户停止关键写入后：
bash promote_production.sh
bash rollback_production.sh
```

灰度发布快照位于 `data/deploy/releases/`，包含编译后的 `bin/team-loop`、`server.py`、`team_loop/` 和静态资源，排除 `target/`、运行数据、Git 元数据和 `.env` 文件。SQLite 快照使用在线 Backup API 并校验 `quick_check`。再次执行灰度会替换灰度数据库，灰度写入不会自动写回正式库。

提升前会检查灰度库中的 MOCK 预览账号。通过检查后，脚本停止灰度和正式进程，保存正式库快照和旧发布路径，再用已验证的发布程序启动并升级现有正式库。灰度验证期间新增的正式数据会保留，灰度测试数据只留在灰度环境。新服务启动失败时自动恢复提升前的快照和旧版本。

`bash rollback_production.sh` 会先创建 `before-rollback-*.db`，再恢复上次提升前的数据库和发布路径。**提升后的新写入会从运行库中撤出**，执行前请协调停写并核对快照。旧发布若指向源码目录，脚本无法恢复已被外部覆盖的源文件。仅切换服务实现时，执行 `TEAM_LOOP_BACKEND=python bash restart_server.sh` 可以保留当前数据库。已指向旧发布快照的环境需通过灰度提升选择新版本。

## 开机自启与自动重启（systemd）

仓库提供 `config/systemd/team-loop.service` 示例，默认路径 `/opt/teamloop`、运行用户 `teamloop`。按实际安装位置和账号调整后复制到 `/etc/systemd/system/`，可使用 `/etc/teamloop.env` 管理环境变量。先停止脚本启动的服务，二者不要同时管理同一个端口。

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now team-loop
sudo systemctl status team-loop
sudo journalctl -u team-loop -f
```

systemd 直接管理 `target/release/team-loop` 并处理崩溃重启。先构建发布版并确保服务账号有执行权限。兼容模块使用 `python3` 或 `TEAM_LOOP_PYTHON`。systemd 使用固定源码目录，如需用灰度发布快照，请同步调整服务的 `WorkingDirectory` 与 `ExecStart`；不要混用两套提升流程。

## 验证

```bash
cargo build --locked
cargo build --locked --release
python3 scripts/linux_service_smoke_test.py
python3 scripts/rust_contract_test.py meeting_participants
node scripts/meeting_participants_test.mjs
```

Linux 服务测试只使用临时目录、随机端口及测试账号，覆盖后台启动、重复启动、重启、灰度隔离、提升、回滚和开发服务停止。测试不会操作真实部署数据库。

## SFDS 需求同步

按 [SFDS 服务配置](SFDS.md#服务配置) 设置 `TEAM_LOOP_SFDS_CONFIG` 并重启。任务在服务进程中运行，无需额外安装定时器。灰度与生产共用环境时请分别确认授权和团队配置。

## Thank You 每周内容分析任务

默认每周一北京时间 09:00 执行 Rust 命令 `team-loop --thanks-analysis`，更新 TOP3 词云。任务不会创建或升级数据库。先将 `config/systemd/team-loop-thanks-analysis.service` 和 `team-loop-thanks-analysis.timer` 放入 `/etc/systemd/system/`，按实际项目路径及运行账号调整。任务和 Web 服务必须使用同一个数据目录/数据库，在 `/etc/teamloop.env` 中配置一致的 `TEAM_LOOP_DATA_DIR` / `TEAM_LOOP_DB_PATH`。

```bash
# 手动运行一次（前台一次性任务，可用于验证）
bash run_thanks_analysis.sh
# 安装配置后启用每周后台定时任务
sudo systemctl daemon-reload
sudo systemctl enable --now team-loop-thanks-analysis.timer
sudo systemctl list-timers team-loop-thanks-analysis.timer
sudo journalctl -u team-loop-thanks-analysis.service
```

定时器使用 `Persistent=true`，机器在执行时间关机时会在恢复后补跑。需要每天更新时，先停用每周 timer，再安装并启用 `team-loop-thanks-analysis-daily.timer`，同样为北京时间 09:00；不要同时启用两种频率。脚本只分析本机感谢记录，不请求外部模型；缺少有效缓存时页面也能即时分析。跨组织榜单仍按接收者直属组织和发送者祖先关系计算。

已有实例切换为 HTTP：更新代码后执行 `TEAM_LOOP_REQUIRE_HTTPS=0 bash restart_server.sh`，并将系统和身份平台回调地址配置为同一个 `http://域名:端口/api/sso/callback`（也支持现有 `/api/auth/oauth/callback` 路径）。若服务由 systemd 管理，应在 unit 的 Environment 中设为 `0`，再 reload/restart。Nginx 若原先配置 80 跳转 443，需同时改用 HTTP 代理配置；程序更新不会自动重载外部 Nginx。
