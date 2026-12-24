# SFDS 历史导入与后台刷新

启用后，在「版本管理 → 转测排期 → 特性需求清单」查看本团队的 SFDS、SR、AR 和本地版本。清单保留未排期的历史特性，可按编号、名称和版本筛选。点版本可打开对应的交付记录。页面查询本地数据库，后台任务随服务运行。

## 同步规则

1. 首次具备有效 SSO 登录态时，按团队的 PBI 和子系统查询所有页，导入接口能返回的全部历史，包含已完成特性。分页按服务端返回的 `pageVo.pageSize` 与 `sum` 计算。列表有 62 条时，每页 10 条需查 7 页，每页 5 条需查 13 页。
2. 默认在上一轮结束后 30 分钟再查列表，发现新增、状态变化和重新打开的 SFDS。每个服务进程只运行一个同步线程，按团队依次处理。未设置定时任务配置的服务保持原有行为。
3. 以 SFDS 的 `process.name` 或字符串状态为准。首次看到「完成」或「已完成」时补齐一次关联需求。下轮状态仍完成、关联标记未变且详情完整时，跳过该项的需求请求。重新打开后恢复刷新。单条 SR 或 AR 完成不代表 SFDS 完成。
4. `isLinkedReq=false` 时不查需求。明确有关联却返回空数组时保留已有需求，显示待重试，后续自动补查。列表缺项不删除历史。网络、登录、分页或结构异常时，保留本团队上一次成功结果，记录失败提示，下轮再试。
5. 按 SFDS 编号去重，遍历特性树和全部关联需求。SR 与 AR 保留父子层级。以请求中的 `sfdsNo` 建立关联，忽略描述富文本中的编号。需求所属 PBI 可能与列表查询的 PBI 不同。

## 服务配置

选择一个能通过 HTTPS 访问 STAR 的 TeamMeeting 实例启用任务。多个实例共用同一数据库时，仅在其中一个实例配置。服务需信任内网签发的证书。首次升级前按现有流程备份数据库。

在仓库根目录执行以下命令，编辑复制出的文件。

```bash
mkdir -p data
cp config/sfds.example.json data/sfds.json
```

```json
{
  "intervalMinutes": 30,
  "teams": {
    "ess/mo/rs": {
      "pbiId": "2799",
      "subSystem": "RS",
      "listEndpoint": "auto",
      "cookieNames": ["REPLACE_WITH_STAR_SSO_COOKIE_NAME"]
    }
  }
}
```

- 团队键填本地组织页面地址中 `/org/` 后的完整小写路径。示例对应 RS，部署前按实际组织核对。每个团队有独立数据和认证配置。刷新间隔可设 1 至 1440 的整数分钟。
- 共享登录模式下，把占位名换成 STAR 需要且浏览器确实发往 TeamMeeting 的 SSO Cookie 名称。多个名称全部匹配才会启用。只填名称。管理员或本团队具有版本查看、新增和编辑权限的 SSO 用户登录并选中该团队时可唤醒任务。用户退出、会话过期或权限失效后，任务停止使用该会话，等待新的有效会话。服务重启后需要重新收到登录用户的请求。
- 若浏览器只把 Cookie 发往 STAR，或需要无人在线也能运行，可将该团队的 `cookieNames` 整项替换为 `"cookieFile": "/etc/teamloop/star-rs.cookie"`。由获授权的内网登录流程维护此文件，内容为单行 `名称=值; 另一名称=值`，省略 `Cookie:` 前缀。每轮重读，登录过期后需更新。限制为服务账号可读，放在仓库、网页目录和备份目录之外。
- 两种模式二选一。TeamMeeting 自身的 `weekly_session` 不会转发。服务只向固定的 STAR 主机发送指定 Cookie，不跟随重定向，不将 Cookie 值写入数据库、审计或前端。切勿提交真实凭据。

使用项目的 Linux 脚本启动时，为服务进程设置配置路径。已有实例可执行以下命令。

```bash
export TEAM_LOOP_SFDS_CONFIG="$PWD/data/sfds.json"
bash restart_server.sh
```

使用 systemd 时，在 `/etc/teamloop.env` 配置 `TEAM_LOOP_SFDS_CONFIG=/绝对路径/sfds.json`，再执行 `sudo systemctl restart team-loop`。Windows 可在原启动命令前设置 `$env:TEAM_LOOP_SFDS_CONFIG = (Resolve-Path .\data\sfds.json).Path`。修改配置后重启生效。取消该环境变量并重启即可停用，已有历史仍可查看。

## 接口核对

两个接口均为 `https://star.sicarrier.com/sfdsManService/rest/sfds/` 下的 JSON POST。下表给出按请求与响应区分的用途。

| 用途 | 请求体示例 | 校验条件 |
|---|---|---|
| 分页列表 | `{"sfdsQueryCondition":{"pageNo":1,"pageSize":10,"pbiId":"2799","subSystem":"RS"}}` | `code=200` 且 `data` 包含 `pageVo` 和 `sfdsTree` |
| 查询一条特性的全部需求 | `{"sfdsNo":"S22026010100001"}` | `code=200` 且 `data` 为需求数组，子项在 `children` |

`listEndpoint` 指定**列表**路径，另一条自动用于查询需求。`auto` 首次以 `relation/queryRelationReq` 请求列表。若返回结构不符或收到 400、404、405、422，则改用 `querySfdsList` 查询列表。后续优先使用上次成功的列表路径。如果内网已明确接口分工，可将此字段直接设为 `querySfdsList` 或 `relation/queryRelationReq`。遇到登录页、无权限、连接错误或其他服务端错误时停止本轮。

## 版本匹配与验收

- 优先匹配完整的 SFDS 编号，其次是版本号、特性编号、分支或名称中的完整英文特性名，最后是唯一的完整中文名称。例如 `V100R001C20B063.FeaExample.01` 可匹配 `FeaExample`。带时间戳的 `.Build` 制品和歧义匹配不自动关联。没有匹配时保留清单，后续补录版本或目标时自动复用历史，无需重查 STAR。
- 每个目标包分别关联该 SFDS 的所有 SR。AR 在树中展开。人工维护的工单和验证、交付、证据、问题单关联保留。同编号存在多个工单来源时保留树，不猜测来源。上游解除关联时，只撤回从未人工维护且无验证、交付、证据或问题单的自动关联，保留工单本身。
- 检查清单的最近同步时间、待重试标记和版本跳转。用同一团队的 `GET /api/releases/sfds` 查看 `sync.stats`，其中 `total` 是接口报告总数，`pages` 是读取页数，`fetched` 是本轮需求查询次数，`skipped` 是跳过的完成项数，`pending` 是待补查数，`endpoint` 是成功使用的列表路径。清单包含历史和嵌套子项，数量可能与当轮顶层列表总数不同。
- 如长时间等待首次同步，检查服务环境变量、团队路径、SSO Cookie 作用域和本地版本权限。出现接口结构错误时核对列表路径。日志只显示同步摘要或错误类型。升级后可用 `python3 scripts/sfds_smoke_test.py` 与 `node scripts/release_sfds_test.mjs` 离线验证，无需内网登录。
