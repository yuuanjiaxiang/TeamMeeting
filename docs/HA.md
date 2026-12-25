# Team Loop 双机主备部署与故障恢复

适用于 `codex/rust-star-guest` 的 Linux Rust 服务，包含 STAR 特性库、版本排期、团队管理和登录数据。现有单机部署可继续使用。只有按本文初始化并安装主备配置后，跨机复制才生效。

**只允许一台机器写库。** 故障接管前，先从云控制台、带外管理或虚拟化平台隔离旧主机并核实结果。不能确定旧主机已停止写入时，保持维护状态。改 DNS、断 SSH、健康检查失败都不能证明原主机已经停止。

| 现场情况 | 先做什么 | 接着看 |
| --- | --- | --- |
| 主机在线，要维护 | 停止入口和写入，最后拉一次 | 第 6 节 |
| 主机无法联系 | 外部断电或可靠隔离，核对副本时间 | 第 7 节 |
| 主机重启后未启动 | 查当前实际主机，核实是否已切换 | 第 8 节 |
| 误删、数据损坏、备份回退 | 冻结复制，保留故障现场 | 第 9 节 |

所有命令假定使用本手册的目录、账号和第 3 节的 `teamloop_ha` 函数。运维终端重连后可重新执行 `teamloop_ha() { sudo /bin/bash /opt/teamloop/scripts/ha_admin.sh "$@"; }`。

## 1. 两台服务器怎样配合

```text
                teamloop.example.com
          统一入口（VIP、负载均衡或 DNS）
                      │ 仅指向当前主机
                      ▼
 A  10.0.0.11                        B  10.0.0.12
 Nginx 443 → 127.0.0.1:8000         Nginx 443 → 本机服务未启动，返回 503
 Rust + STAR + 感谢统计              systemd 每 5 分钟主动拉取
 本地 SQLite WAL  ──一致性快照───▶   本地多份校验副本
                 ◀── 受限 SSH 请求
```

- 统一域名由两机之外的入口或现有网络设施控制。两台机器安装相同的 Nginx 配置，仅转发到本机。切换只改一个入口目标。没有负载均衡时可改 A 记录，预先把 TTL 调低至例如 60 秒，客户端仍可能缓存。不要配置双 A 记录轮询。
- 主机收到拉取请求后用 SQLite Backup API 生成独立快照，包含已经提交的 WAL 数据。备机验证主机密钥、节点身份、结构版本、长度、SHA-256、完整性、外键和根管理员。传输正常退出并完成校验后才发布。无共享数据库、无双向合并、无第二个可写进程。严禁直接同步运行中的 `.db` 文件或把 WAL 库放在 NAS、NFS、SMB 上。
- **恢复点**取决于最近成功的快照。默认每 5 分钟拉一次，突发故障通常可能丢掉一个周期及传输期间的写入。超过 900 秒默认拒绝接管，复制中断时损失可能更大。**恢复时间**包含隔离、校验、恢复、启动和入口切换，须在实际环境演练计时。两节点无法仅靠对方失联安全仲裁，系统不会自动夺主或自动回切。
- 只同步 SQLite 内的数据。系统配置文件、证书、SSH 密钥、STAR Cookie、历史备份文件和其他外部文件单独配置或备份。数据库内可能有员工信息、SSO 配置和会话，副本按生产敏感数据管理。磁盘加密，限制运维权限，保留独立的异地加密备份和离线摘要。
- 示例采用数据库 15 MiB、24 份副本。正常时备机当前周期约占 360 MiB，每天约传输 4.22 GiB。另计主库、WAL、临时文件、历次切换的抢救备份和每日备份。可按业务容忍度同步调整复制周期、过期阈值和容量。数据库增长后需重新测量带宽及校验耗时。

## 2. 准备两台机器

统一路径为 `/opt/teamloop`，数据为 `/var/lib/teamloop/weekly_team.db`，系统账号为 `teamloop`。示例节点名为 `a`、`b`，集群名为 `prod`。替换示例域名、IP 和证书路径。若改数据库路径，环境文件、运维命令、SSH 强制命令和 systemd 保护路径需同时修改。

两机均需 Linux、systemd 243+、OpenSSH 客户端及服务端、Python 3.10+、Nginx、curl 和同步的系统时钟。两机安装同一提交、同一版本的程序。构建机需 Rust 1.88+、Cargo、C 编译工具链。下文以 Bash 和具备 sudo 权限的运维账号操作。

```bash
# 新安装时获取代码。已有仓库先确认工作区干净，再执行 fast-forward 更新。
git clone --single-branch -b codex/rust-star-guest https://github.com/yuuanjiaxiang/TeamMeeting.git
cd TeamMeeting
git rev-parse HEAD
cargo build --release --locked
# 先在隔离目录验证，两条测试均使用临时数据和本机随机端口
TEAM_LOOP_TEST_BIN="$PWD/target/release/team-loop" python3 scripts/ha_smoke_test.py
python3 scripts/nginx_linux_smoke_test.py
```

**已有实例先做好可验证的独立备份，保留原配置和版本。** 在维护窗口关闭旧启动脚本、旧 systemd 服务、定时任务及守护进程，确认没有旧服务占用数据库。先在隔离副本验证旧表升级。正式库迁移到新目录时使用已验证的 SQLite 一致性快照，保留原库及其旁文件。不要在 B 上创建空的业务数据库。

以下为首次安装到空目录的示例。已有同名账号或配置时保留现有值，逐项合并。服务账号需要可执行受限 SSH 命令的 shell，禁止密码登录和交互式运维，管理员另用自己的账号。账号须符合主机的 SSH 账号有效期和公钥登录策略。

```bash
getent passwd teamloop || sudo useradd --system --user-group --create-home \
  --home-dir /var/lib/teamloop --shell /bin/sh teamloop
sudo install -d -m 0700 -o teamloop -g teamloop /var/lib/teamloop /var/lib/teamloop/backups
sudo install -d -m 0755 /opt/teamloop /opt/teamloop/target /opt/teamloop/target/release /etc/teamloop
# 从已核对的源码目录安装，保持程序和脚本由 root 管理
git archive HEAD | sudo tar -x --no-same-owner -C /opt/teamloop
sudo install -m 0755 target/release/team-loop /opt/teamloop/target/release/team-loop
cd /opt/teamloop
sudo test -e /etc/teamloop.env || sudo install -m 0600 config/systemd/team-loop-ha.env.example /etc/teamloop.env
sudoedit /etc/teamloop.env
```

| 参数 | A | B |
| --- | --- | --- |
| `TEAM_LOOP_HA` | `1` | `1` |
| `TEAM_LOOP_HA_SOURCE` | `teamloop@10.0.0.12` | `teamloop@10.0.0.11` |
| `TEAM_LOOP_HA_KEY` | A 本机的拉取私钥路径 | B 本机的拉取私钥路径 |
| `TEAM_LOOP_HA_KNOWN_HOSTS` | 固定 B 的主机公钥 | 固定 A 的主机公钥 |
| `TEAM_LOOP_HA_KEEP` | 24 | 24 |
| `TEAM_LOOP_HA_MAX_AGE` | 900 秒 | 900 秒 |
| `TEAM_LOOP_HA_MAX_MB` | 单份上限 1024 MiB | 单份上限 1024 MiB |
| `TEAM_LOOP_REQUIRE_HTTPS` | TLS 用 1，受控内网 HTTP 用 0 | 与 A 相同 |

`TEAM_LOOP_HA_PORT` 默认为 22。非标准端口在 known_hosts 中使用 `[IP]:端口`。STAR 接入见仓库 `docs/SFDS.md`。两机分别准备 `/etc/teamloop/sfds.json` 和受限凭据，避免把真实 Cookie 写入 Git。SSH、应用后端、管理端和公网流量分区，8000 仅监听回环地址，SSH 仅允许对端及授权管理网。

**仅 A 准备已有的正式数据库。** 文件归 `teamloop:teamloop`，权限 0600。需要升级时，在首次启用主备前执行以下命令。`test -s` 防止误建空库。全新系统先在独立的受控单机环境初始化、修改默认密码并核对根管理员，再导入已验证的快照。

```bash
cd /opt/teamloop
sudo -u teamloop test -s /var/lib/teamloop/weekly_team.db &&
  sudo -u teamloop env TEAM_LOOP_DATA_DIR=/var/lib/teamloop \
    TEAM_LOOP_DB_PATH=/var/lib/teamloop/weekly_team.db \
    /opt/teamloop/target/release/team-loop --migrate-only
```

## 3. 设置单用途 SSH 与节点角色

两端各生成一套专用拉取密钥。下列命令仅用于首次配置。私钥留在本机，仅交换 `replica.pub` 和服务器公钥。通过受信控制台或现有可信渠道核对公钥指纹，禁止直接信任网络扫描结果。

```bash
sudo ssh-keygen -t ed25519 -N '' -f /etc/teamloop/replica
sudo chown teamloop:teamloop /etc/teamloop/replica
sudo chmod 0600 /etc/teamloop/replica
sudo cat /etc/teamloop/replica.pub
sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
sudo cat /etc/ssh/ssh_host_ed25519_key.pub
sudoedit /etc/teamloop/known_hosts /etc/teamloop/authorized_keys
sudo chown root:root /etc/teamloop/known_hosts /etc/teamloop/authorized_keys
sudo chmod 0644 /etc/teamloop/known_hosts /etc/teamloop/authorized_keys
```

A 的 `known_hosts` 单行示例，B 上交换 IP 并填入 A 的主机公钥。

```text
10.0.0.12 ssh-ed25519 REPLACE_WITH_B_HOST_PUBLIC_KEY
```

A 的 `authorized_keys` 单行示例，B 上交换 IP 和对端拉取公钥。这里的 IP 是 SSH 服务端实际见到的来源地址。请勿将个人登录公钥放进此文件。

```text
from="10.0.0.12",restrict,command="/usr/bin/python3 -I /opt/teamloop/scripts/ha.py --database /var/lib/teamloop/weekly_team.db export" ssh-ed25519 REPLACE_WITH_B_REPLICA_PUBLIC_KEY
```

建议把包内 `config/ssh/team-loop-ha.conf` 放到 sshd 配置末尾的合适位置，使其仅匹配 `teamloop`。保证全局 `PermitUserEnvironment no`，检查允许转发的环境变量。若主配置在开头包含 `sshd_config.d`，请避免把 Match 块插到后续全局指令之前。先保留原 SSH 管理会话，执行 `sudo sshd -t` 和 `sudo sshd -T -C user=teamloop,host=teamloop.example.com,addr=10.0.0.12` 核对最终策略，再按系统发行版重载 `ssh` 或 `sshd`。确认管理员可另开连接。不要关闭现有管理通道。

在**每台机的运维终端**定义以下函数。仓库中的 `scripts/ha_admin.sh` 通过 systemd 读取 `/etc/teamloop.env` 并以服务账号运行，确保定时与手动操作使用同一份配置。

```bash
teamloop_ha() { sudo /bin/bash /opt/teamloop/scripts/ha_admin.sh "$@"; }
```

先在 B 初始化备机。确认 B 上没有业务进程或可写库后，在 A 初始化主机。两端独立操作，切勿同时初始化两个主机。

```bash
# B
teamloop_ha init --node b --peer a --cluster prod --role standby
teamloop_ha status
# A
teamloop_ha init --node a --peer b --cluster prod --role primary --peer-fenced b
teamloop_ha check
```

`--peer-fenced` 是操作人员对外部隔离结果的确认，脚本本身不会关停另一台机器。`.ha` 状态目录和节点身份只初始化一次，不复制到另一台机器。禁止手工改角色、删除锁文件或同步整份数据目录。主备启用时 Rust、兼容任务和运维工具检查本机角色及内核启动 ID。主机使用 `synchronous=FULL`，主程序和后台任务占用共享写入锁，降级、恢复和接管要求独占。进程异常退出可在本次开机内自动重启，整机重启需要重新确认角色。

## 4. 启动后台服务和复制

两机都执行。下列配置假设使用第 2 节的标准路径，包含 systemd 对副本、角色文件和 SSH 私钥的访问限制。

```bash
cd /opt/teamloop
sudo install -m 0644 config/systemd/team-loop.service \
  config/systemd/team-loop-thanks-analysis.{service,timer} \
  config/systemd/team-loop-ha-pull.{service,timer} /etc/systemd/system/
for unit in team-loop.service team-loop-thanks-analysis.service; do
  sudo install -D -m 0644 config/systemd/team-loop-ha-primary.conf \
    "/etc/systemd/system/$unit.d/ha.conf"
done
sudo systemctl daemon-reload
sudo systemd-analyze verify team-loop.service team-loop-thanks-analysis.service \
  team-loop-ha-pull.service team-loop-ha-pull.timer
sudo systemctl enable team-loop.service
sudo systemctl enable --now team-loop-thanks-analysis.timer team-loop-ha-pull.timer
```

```bash
# A
sudo systemctl start team-loop.service
curl -fsS http://127.0.0.1:8000/api/health
# B
sudo systemctl start team-loop-ha-pull.service
sudo journalctl -u team-loop-ha-pull.service -n 12 --no-pager
teamloop_ha check
```

B 应显示 `role=standby`、`ready=true`、`age_seconds` 和 `latest`。`latest` 是快照 ID，保留原始数字字符串。B 不启动 HTTP 服务，后台 STAR 任务随主进程运行，Thank You 统计每周一执行，复制定时器仅在备机真正拉取。禁止混用旧版后台脚本或通过灰度提升、回滚直接覆盖受保护的正式库。升级时停下复制和业务写入，备份，更新两端同一版本，在主机升级后验证，最后恢复复制。

## 5. 两端 Nginx 和统一域名

两种模式选一种，两台机器一致。应用始终绑定 `127.0.0.1:8000`，Nginx 覆盖客户端自带的真实 IP 和协议头，限制主机名，禁止自动重试请求。应用后端未启动时返回 503 和 `Retry-After: 30`。写请求超时先查询业务状态，避免重复提交。不要在此层配置 `backup` 指向另一台 SQLite 写入端。

**外网或跨网段使用 HTTPS。** 两端都部署适用于同一域名的证书和密钥，私钥仅供 Nginx 主进程读取，`TEAM_LOOP_REQUIRE_HTTPS=1`。80 端口用 308 跳转，保留方法和请求体。下载包中的 `nginx/team-loop-https.conf` 是以下命令的渲染结果。

```bash
cd /opt/teamloop
bash scripts/nginx_proxy.sh render --domain teamloop.example.com \
  --certificate /etc/ssl/team-loop/fullchain.pem --key /etc/ssl/team-loop/privkey.pem \
  --output "$HOME/team-loop-https.conf"
sudo install -m 0644 "$HOME/team-loop-https.conf" /etc/nginx/conf.d/team-loop.conf
sudo nginx -t && sudo systemctl reload nginx
```

**受控内网可用 HTTP。** 登录、Cookie 和资料可能以明文传输，只在安全内网并限制访问源后使用。两机均设 `TEAM_LOOP_REQUIRE_HTTPS=0`，`TEAM_LOOP_TRUST_PROXY=1`，重启当前主机应用使环境变量生效。包内对应 `nginx/team-loop-http.conf`。

```bash
cd /opt/teamloop
bash scripts/nginx_proxy.sh render --http-only --domain teamloop.example.com \
  --output "$HOME/team-loop-http.conf"
sudo install -m 0644 "$HOME/team-loop-http.conf" /etc/nginx/conf.d/team-loop.conf
sudo nginx -t && sudo systemctl reload nginx
```

已有站点先另存旧配置到 `conf.d` 外。若 Nginx 尚未运行，先执行 `sudo nginx -t && sudo systemctl enable --now nginx`。保留同域名唯一站点，配置生成器不会修改系统服务。入口带独立代理时优先用四层透传，若使用七层代理，只向明确可信的代理地址开放 Nginx，并按真实代理链配置 `set_real_ip_from` 和 `real_ip_header`。当前模板直接信任 TCP 对端，禁止信任任意客户端提供的地址。默认关闭站点访问日志，错误日志仍可能包含请求参数，需限制访问和留存。

两边身份平台和应用的 SSO 回调统一为对外域名和协议，例如 `https://teamloop.example.com/api/sso/callback`，使用 HTTP 时对应修改。用 `--resolve` 逐台验证真实证书、Host 和返回码，无需提前修改 DNS。私有 CA 用 `--cacert` 指定。HTTP 模式改用 80 和 `http://`。

```bash
for ip in 10.0.0.11 10.0.0.12; do
  curl -sS --max-time 8 --resolve "teamloop.example.com:443:$ip" \
    -o /dev/null -w "$ip %{http_code}\n" https://teamloop.example.com/api/health
done
```

初始预期 A 返回 200，B 返回 503。统一入口只指向 A。切换完成后两端结果互换。两端都返回 200 时立即冻结流量并排查双写。健康检查只用 GET，不能单靠 503 或超时触发接管。

## 6. 计划切换 A → B

按顺序逐台执行，不并行。先在入口进入维护状态，等待在途请求结束。用第 3 节的函数执行运维命令。每一步都检查返回值，失败时不要继续切入口。

```bash
# B 先停定时拉取，等待正在运行的任务结束
sudo systemctl stop team-loop-ha-pull.timer
sudo systemctl status team-loop-ha-pull.service --no-pager  # 空闲的 oneshot 为 inactive

# A 停止所有业务写入，保留 SSH 只读导出能力
sudo systemctl stop team-loop-thanks-analysis.timer team-loop-thanks-analysis.service team-loop.service
sudo systemctl is-active team-loop.service  # 此时应显示 inactive，对应非零退出码

# B 手工完成最后一次同步，记录 journal 中 received 及 check 中 latest，两者应一致
sudo systemctl start team-loop-ha-pull.service
sudo journalctl -u team-loop-ha-pull.service -n 8 --no-pager
teamloop_ha check

# A 取消本机写权限，确认结果为 standby，再从统一入口移除 A
teamloop_ha demote
teamloop_ha status
```

B 核实 A 已停写并降级，再执行下列命令。`read` 处输入刚核实的快照 ID。请勿用未检查的管道直接自动接管。切换时原机的备份不会被删除。

```bash
# B
read -r -p '核实的最后一次快照 ID ' snapshot
teamloop_ha promote --peer-fenced a --snapshot "$snapshot"
teamloop_ha check
sudo systemctl start team-loop.service team-loop-thanks-analysis.timer
curl -fsS http://127.0.0.1:8000/api/health
```

按第 5 节直连 B 验证，再将统一入口切到 B。重新登录并检查组织权限、特性库、最新 SR 与版本排期、当天会议和一条最近业务记录。核对 STAR 日志和 Thank You 定时器。原主机重新成为备机后按下列步骤启动反向复制。

```bash
# A
sudo systemctl start team-loop-ha-pull.timer
sudo systemctl start team-loop-ha-pull.service
teamloop_ha check
# B 的复制定时器可重新开启。主机上的拉取因角色检查跳过
sudo systemctl start team-loop-ha-pull.timer
```

## 7. A 突然故障，B 应急接管

1. 记录故障时间，停止流量。通过带外管理断电、停虚拟机或等效手段隔离 A，禁止自动拉起，记录隔离证据。**无法确认隔离时不要执行 promote。**
2. 在 B 停止 `team-loop-ha-pull.timer`，等待当前任务结束。执行 `teamloop_ha check`，核对 `cluster`、`node`、`peer`、`latest`、`created_utc`、`age_seconds`。记录最近可能丢失的写入范围。`status` 仅列出身份及副本元数据，`check` 才会复核文件。无可用副本时按第 9 节处理。
3. 按第 6 节 B 的 `promote`、启动、验收和切入口步骤执行。若副本已过期或选择更早的版本，先由业务负责人确认损失窗口，记录理由，额外传入 `--accept-data-loss`。该参数不能跳过摘要、结构或管理员检查。最新副本损坏时用 `teamloop_ha status` 查看 `snapshots`，明确选取其他 ID。
4. 通知用户重新登录。恢复操作会撤销快照中的所有现存会话、清空在途 SSO 登录状态，并写入 `ha.promote` 或 `ha.recover` 审计。检查快照之后的离职、授权撤销、密码和 SSO 密钥变更，必要时重新封禁或轮换。故障期间已产生外部效果的提交先人工核对再补录。

## 8. 重启、旧主机归队和回切

- 普通进程退出由 systemd 在当前开机周期重启。主机整机重启后显示 `locked`，不会自行恢复写入。**确认 B 从未接管、已隔离且 A 仍有最新有效数据**，才可在 A 执行 `teamloop_ha resume --peer-fenced b`，再 `sudo systemctl start team-loop.service`。若无法判断，维持隔离并核对两端记录。
- 若 B 已接管，在控制台保持 A 与业务入口隔离，禁用其业务服务自动启动。A 启动后先确认无写入进程，对 `primary` 或 `locked` 状态执行 `teamloop_ha demote`。已是 `standby` 时无需再次降级。禁止对 A 执行 `resume`。保全原数据和日志，比较最后时间点并人工补录差异。确认 A 降级后再恢复受限 SSH 和反向拉取。每次降级都会开启新的副本周期，旧周期的快照不会被自动选用。
- 回切前先在 A 成功获取 B 的新快照。将第 6 节的 A 与 B 完整对调，包括 `--peer-fenced b` 和入口目标。只允许从当前主机向备机复制。若 B 已产生业务写入，直接切回旧库会丢数据。

## 9. 误删、坏库和独立备份恢复

复制也会带走业务误删。发现异常立即停复制定时器、停止写入，保全两机库和副本。优先在隔离环境验证恢复点。保留应用原有的每日自动备份，默认保留 30 天，可在管理界面调整。建议每天将一份已验证的独立快照及其 SHA-256 清单存入另一故障域的加密、只读或不可变存储。定期做离线还原演练。密钥、摘要和数据库分开保管。

若可用数据就在当前周期的备机快照内，按第 7 节选择误删前的 ID。若要从独立备份恢复，将其下载到待恢复机的私有目录（如 `/var/lib/teamloop/recovery`），权限 0600，归 `teamloop`。使用可信备份系统当时记录的摘要，核对集群、版本、根管理员及备份时间。禁止拿未核实来源的文件直接恢复。

示例在 B 执行。先完成对 A 的隔离并停止 B 上的应用、感谢统计和拉取任务，确认 B 是 `standby`。两机全损时用同版本程序在新机器按第 3 节初始化空备机后再恢复。

```bash
teamloop_ha status
read -r -p '独立备份的绝对路径 ' source_db
read -r -p '备份清单中的 SHA-256 ' expected_hash
teamloop_ha recover --peer-fenced a --file "$source_db" \
  --sha256 "$expected_hash" --accept-data-loss
teamloop_ha check
sudo systemctl start team-loop.service team-loop-thanks-analysis.timer
curl -fsS http://127.0.0.1:8000/api/health
```

恢复在私有临时库完成校验和会话清理。存在可读旧库时，先在 `/var/lib/teamloop/weekly_team.db.ha/rescue/` 留下原库的独立快照并输出摘要，再用 SQLite 事务写回。首次接管使用同一文件系统原子落库。最终检查通过才发布主机角色。保留原快照，切换中断时先核对角色和现场再决定是否重试。

若旧库已损坏，抢救备份检查会阻止覆盖。保持两端隔离并停掉相关进程，由管理员把 `weekly_team.db` 及同名 `-wal`、`-shm`、`-journal` 如有一并移入独立的 0700 隔离目录，保留 `weekly_team.db.ha` 原位，核实原路径已没有孤立旁文件后再恢复。严禁直接删除 WAL、替换运行中的数据库或重复执行 `init`。

## 10. 巡检与故障定位

```bash
# 两台机器分别执行。退出码非零或输出不合预期都需要排查
teamloop_ha status
teamloop_ha check
sudo systemctl list-timers 'team-loop-*'
sudo journalctl -u team-loop-ha-pull.service -u team-loop.service --since '1 hour ago' --no-pager
df -h /var/lib/teamloop
timedatectl status
```

| 现象 | 处理 |
| --- | --- |
| 备机 10 分钟没有新副本 | 立即预警，查 timer、SSH 密钥和时钟。超过 15 分钟 `check` 默认失败。按实际 SLA 将输出和退出码接入监控，建议错开整 5 分钟拉取时刻 |
| 主机进程正常但入口 503 | 先查本机 GET `/api/health`、角色、端口与 Nginx 错误日志，再查入口。主机 `check` 检查的是数据和角色，不能代表 HTTP 已运行 |
| SSH 主机密钥变化 | 通过带外渠道核实来源及轮换记录，确认后更新 known_hosts。不得关闭严格主机校验 |
| 数据库结构不匹配或外键错误 | 核对两端提交和数据升级结果，修复来源后重拉。最近一次有效副本不会被失败的传输替换 |
| 快照过大、磁盘不足、校验超时 | 核对 `TEAM_LOOP_HA_MAX_MB`、磁盘、库大小和链路。SSH 传输超时 240 秒，定时任务 270 秒。先确保可用恢复点，再安全归档过往周期与 rescue 文件 |
| 写入锁冲突 | 停止应用和感谢任务，等待 STAR、复制和校验完成。不要删除锁文件 |
| SSH 允许登录但返回空内容 | 核对对端角色、命令绝对路径和文件权限。检查 sshd 的有效 Match 配置和对端 SSH 日志 |

建议每季度进行一次完整的停写、接管、反向复制、回切和异地恢复演练。记录上次有效快照时间、停机时间、实际丢失记录、恢复耗时、权限复核和负责人员。若业务要求自动接管或几乎零数据损失，应另行建设具备独立仲裁、强制隔离及同步复制的架构。
