# Team Loop HTTP API

## 1. 通用约定

Linux 默认由 [Rust 服务](RUST.md) 提供原有接口。`GET /api/health` 增加 `engine` 字段。响应头 `X-Team-Engine` 标记处理链路，`rust` 表示原生处理，`compat` 表示由本地兼容模块返回。成功恢复数据库会撤销会话和待完成的 SSO 登录，前端重新加载后需要重新登录。

- 基础地址：`http://<host>:<port>`；
- 数据格式：除静态文件外均使用 JSON；
- 日期格式：`YYYY-MM-DD`；
- 时间格式：本地时间 ISO 8601；
- 登录后由浏览器 Cookie 维持会话；
- 组织路由格式为 `/org/<根>/<子团队>/...`；前端 API 请求通过 `X-Team-Org-Path` 传递当前组织路径，服务端仍会按登录人的可访问范围二次校验；
- 错误响应：`{"error": "可读错误原因"}`；
- 未登录通常返回 401，无权限返回 403，资源不存在返回 404；并发编辑冲突返回 409。

公共域名由本机 Nginx 提供 HTTPS，后端基础地址保持 `http://127.0.0.1:8000`。生产部署默认允许 HTTP 登录、SSO 和所有写请求。`TEAM_LOOP_REQUIRE_HTTPS=1` 可显式启用 HTTPS 限制。设置 `TEAM_LOOP_TRUST_PROXY=1` 后，后端仅接受回环代理传入的 `X-Forwarded-For` 与 `X-Forwarded-Proto`；HTTPS 会话 Cookie 增加 `Secure`。

示例：

```javascript
const response = await fetch("/api/morning-items?date=2026-07-12", {
  credentials: "same-origin",
});
const data = await response.json();
if (!response.ok) throw new Error(data.error || "请求失败");
```

不要在 URL 查询参数中传递账号或密码。

## 2. 认证

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/login` | 登录，正文包含 `username`、`password` |
| GET | `/api/sso/login` | 发起 OAuth2/OIDC 授权码登录，生成一次性 state、nonce 和 PKCE 校验参数后跳转身份平台 |
| GET | `/api/sso/callback` | OAuth2/OIDC 回调，完成换令牌、按工号关联账号和会话签发后跳回首页 |
| POST | `/api/sso/diagnose` | 管理员检查已保存 SSO 配置；可提交一次性 `access_token` 验证 UserInfo 字段映射、账号匹配和建议团队，令牌不持久化 |
| POST | `/api/logout` | 退出并清除当前会话 |
| GET | `/api/me` | 当前用户、权限、模块目录和公开设置 |
| PATCH | `/api/me/password` | 修改当前用户密码 |
| GET | `/api/sessions` | 查询当前账号的登录设备和会话 |
| DELETE | `/api/sessions/{id}` | 撤销指定会话；可撤销当前设备 |
| GET | `/api/health` | 服务、环境、版本和数据库健康状态 |

登录示例：

```json
{
  "username": "employee-id",
  "password": "current-password"
}
```

SSO 回调成功后跳转到账号当前所属组织，例如 `/org/ess/mo/ws?sso=success`；失败时跳转到 `/?sso_error=<可读原因>`。开启自动登录后，前端仅在一次页面会话中自动发起一次 SSO；失败、主动退出、访客浏览或选择系统账号都会停止自动跳转。首次登录可自动建号，新账号返回 `classification_pending=1` 并使用 `guest` 只读权限。SSO 群组匹配结果只写入 `suggested_org_unit_id`，不会在登录过程中直接迁移已有账号或历史数据；管理员确认用户类型和团队后才正式生效。`/api/me` 只公开 SSO 是否可用、是否自动登录、是否强制 HTTPS 及按钮文案，不返回任何端点、Issuer、Client ID 或 Client Secret。

## 3. 用户、成员与权限

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/api/users` | 查询或创建用户 |
| PATCH/DELETE | `/api/users/{id}` | 修改或软删除用户 |
| PATCH | `/api/users/bulk-type` | 将 `user_ids` 中的账号批量调整到指定 `user_type` |
| PATCH | `/api/users/bulk-org` | 将 `user_ids` 中的账号批量调整到指定 `org_unit_id` |
| PATCH | `/api/users/bulk-suggested-org` | 为 `user_ids` 中存在 SSO 团队建议的账号采用各自建议组织；没有建议的账号跳过 |
| DELETE | `/api/users/bulk-delete` | 软删除 `user_ids` 中的账号，撤销登录会话并逐条写入回收站；禁止包含当前登录账号 |
| GET | `/api/org-context` | 获取当前路由选择、可访问组织和可见组织范围 |
| GET/POST | `/api/org-units` | 管理员查询或创建组织层级 |
| PATCH/DELETE | `/api/org-units/{id}` | 修改或删除组织；存在子组织或有效用户时禁止删除 |
| GET/POST | `/api/user-types` | 查询或创建用户类型；创建时可指定 `copy_from` 复制权限 |
| POST | `/api/user-types/{code}/impact` | 预评估权限或参与名单变化及受影响账号 |
| PATCH | `/api/user-types/{code}/permissions` | 更新名称、说明、模块操作权限与独立业务参与名单；支持 `expected_version` |
| DELETE | `/api/user-types/{code}` | 删除没有有效用户的类型；访客模板及最后一个可分配类型不可删除 |
| GET/POST | `/api/members` | 查询成员或维护当前成员资料 |
| PATCH | `/api/members/{id}` | 更新成员资料 |
| PATCH | `/api/members/order` | 管理员提交当前组织路由全部可见成员 ID，调整成员卡片顺序 |

用户与成员是一一关联的业务实体。新增用户必须指定有效用户类型，不能指定 `guest`。单次批量操作最多处理 200 个有效账号；删除用户后历史记录保留，成员列表不再展示该用户。

`PATCH /api/members/order` 的 `member_ids` 必须恰好覆盖当前组织路由中有效且参与成员展示的全部成员，不能提交其他组织的成员或遗漏当前成员。服务端按组织上下文重新计算集合后再写入顺序，避免管理员在下级团队排序时误改其他团队。

用户同时归属一个组织层级。组织的 `visibility_mode` 支持：`all`（可切换全组织）、`subtree`（可切换本层及全部下级）、`unit`（只能切换本层）。成员页仍可按授权范围查看组织树；早例会、排班、签到和红黑榜的人员名单与业务记录只取当前选中组织的直接成员。Thank You 的接收人候选可向当前组织的可访问下级扩展，上级会议和公告则向下级只读透传。管理员可以访问全部组织，但切换组织后仍按所选层级的业务规则重新过滤。

用户类型的 `participation` 与模块权限互相独立，包含 `members`、`morning`、`rules`、`thanks` 四个布尔值。例如拥有红黑榜查看权限，并不代表账号必须进入积分名单。类型更新和早例会编辑使用版本号防止覆盖其他管理员或成员刚提交的修改。

## 4. 团队讨论区

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/api/team-posts` | 获取讨论主题列表或发表主题；支持分类、状态、关键词、排序和分页 |
| GET | `/api/team-posts/{id}` | 获取主题详情、回复树与回应统计，并记录浏览量 |
| PATCH | `/api/team-posts/{id}` | 作者编辑标题、正文、分类和状态；管理员还可置顶，公告分类仅管理员可用 |
| DELETE | `/api/team-posts/{id}` | 作者或管理员软删除主题并写入回收站 |
| POST | `/api/team-posts/{id}/replies` | 回复主题或指定父回复 |
| POST | `/api/team-posts/{id}/reactions` | 对主题添加或取消 Emoji 回应 |
| DELETE | `/api/team-replies/{id}` | 回复作者或管理员软删除回复 |
| POST | `/api/team-replies/{id}/reactions` | 对回复添加或取消 Emoji 回应 |

主题列表只返回未删除数据。上级组织的 `announcement` 主题向下级只读透传，下级成员可回复和回应，但不能编辑、删除或置顶原公告；普通主题不跨组织透传。主题删除后，其回复和回应随主题隐藏；管理员从回收站恢复主题时，原回复与回应一并恢复。所有分类、置顶和删除权限必须由服务端校验，不能依赖前端按钮是否可见。
| POST | `/api/team-replies/{id}/reactions` | 对楼中回复添加/取消回应 |
| DELETE | `/api/team-replies/{id}` | 删除自己的回复及子回复 |

服务端会校验消息和回复长度，不应依赖前端 `maxlength` 作为唯一限制。

### 团队时刻

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/team-moments` | 查询当前选中团队的有效团队时刻；可传 `year`、`keyword`，不继承祖先数据 |
| POST | `/api/team-moments` | 发布团队时刻，`images` 最多 6 张 Base64 图片 |
| PATCH | `/api/team-moments/{id}` | 修改事迹并通过 `new_images`、`remove_image_ids` 调整图片 |
| DELETE | `/api/team-moments/{id}` | 软删除并进入回收站 |
| GET | `/api/team-moment-images/{id}` | 在模块与组织权限校验后返回图片二进制 |

团队时刻使用独立 `moments` 模块权限。图片只允许 JPG、PNG、WebP，单张解码后最大 5 MB；浏览器请求不能绕过服务端组织范围。

图片 URL 带有服务端校验后的当前组织路径和基于创建时间的版本参数，并返回禁止缓存响应头。原生 `<img>` 请求不会携带 `X-Team-Org-Path`，因此图片接口会重新校验 URL 中的 `org` 参数是否属于当前用户可访问范围；该参数不能用于越权访问。版本参数用于避免灰度/正式数据库切换或恢复备份后复用相同图片 ID 时显示旧图。

## 5. 早例会与归档

`GET /api/morning-items?date=YYYY-MM-DD` 除当天事项外，还会返回上一个工作日完成且当天没有新记录的事项。该类记录带 `retained_from_previous_workday=true` 和 `retained_from_date`，仅用于早会回顾，不能在新日期修改；响应同时给出 `retained_completed_count`。工作日当前按周一至周五计算。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/api/morning-items` | 按日期查询或新增事项；管理员 GET 可传当前可访问子树中的 `user_id` 只读查看工作台 |
| GET | `/api/morning-items/version` | 返回当天早例会轻量版本号，供前端轮询是否有他人更新 |
| GET | `/api/morning-items/report?from=YYYY-MM-DD&to=YYYY-MM-DD` | 只读进展汇总；沿用早例会查看权限和当前层级参与名单，范围 1 至 93 天，不允许未来截止日 |
| PATCH | `/api/morning-items/order` | 管理员提交当前层级完整参会人员 ID，保存早例会显示顺序 |
| PATCH/DELETE | `/api/morning-items/{id}` | 更新或删除可编辑事项 |
| GET | `/api/morning-items/{id}/history` | 获取事项跨日进展 |
| GET | `/api/archive/years` | 按可见团队和来源模块统计，会议议题按会议日期归档 |
| GET | `/api/archive/search` | 检索会议、议题、讨论、回复、团队时刻和早例会，组织范围与来源页面一致 |

历史日期只读。未完成事项由服务端按日继承，客户端不应自行复制。更新或删除时传入查询结果中的 `version` 作为 `expected_version`，收到 409 后应重新加载数据。前端每 12 秒查询轻量版本号；没有正在编辑时自动刷新，有未保存输入时只显示“有更新”并由用户手动刷新，避免覆盖输入。管理员排序必须恰好提交当前层级中纳入早例会的全部有效账号。

每日事项新增只读字段：`last_progress_date`（最近手动更新记录日）、`idle_workdays`（至查看日经过的周一至周五天数）、`needs_attention`、`is_overdue`、`due_today`、`is_stale`。自动继承不算手动更新；有风险、逾期、今日到期和待跟进标志均排除已完成事项。原有字段和写接口不变。

进展汇总响应为 `{from, to, organization, items, summary}`。`summary` 包含 `total/completed/active/risk/overdue/stale/members`；`items` 含事项标题、当前负责人姓名和账号、进展、状态、优先级、风险、到期日、`chain_id`、`start_date`、`period_updates` 及上述跟进标志。按根事项链合并截至 `to` 的最后一条记录，包含未完成事项与期间完成事项，排除最新快照已删除的链。`period_updates` 为期间发生手动更新的每日记录条数，并非点击保存次数。接口不调用跨日继承，不生成任何业务记录；读取历史范围也遵守当前组织、账号有效性和参与资格，不是历史组织结构的审计快照。

## 6. 流程中心

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/api/process-templates` | 查询可用模板；所有已登录且可查看流程中心的成员可在当前团队创建模板 |
| PATCH/DELETE | `/api/process-templates/{id}` | 创建人修改自己的模板时提交审批；管理员修改可直接生效；停用规则保持不变 |
| GET | `/api/process-template-approvals?status=pending` | 管理员查询当前团队模板变更申请，返回正式版、拟修改版和版本冲突状态 |
| PATCH | `/api/process-template-approvals/{id}` | 管理员通过或驳回变更，正文为 `action=approve|reject` 与可选 `review_note` |
| GET/POST | `/api/process-instances` | 查询个人/团队流程，或从模板生成个人流程 |
| PATCH/DELETE | `/api/process-instances/{id}` | 修改名称、截止日期，或取消允许操作的个人流程 |
| PATCH | `/api/process-instance-items/{id}` | 勾选或取消单个流程节点 |

模板项通过请求字段 `key` 和 `parent_key` 建立父子关系：`parent_key` 为空表示并行起点，指向较早步骤表示其下游节点；同一父节点可以有多个子节点形成分支。父节点必须出现在子节点之前，且必做节点不能依赖可选节点。查询结果使用 `parent_item_id` 返回关系。

前端脑图编辑器只是上述有序父子关系的可视化投影：点击图中节点编辑属性，新增子步骤写入该节点的 `parent_key`，新增并行线写入空 `parent_key`。服务端仍以请求数组顺序与父子约束为准，不接收坐标作为业务事实。

模板查询会返回当前团队与祖先团队启用的模板；祖先模板标记为 `inherited=true`，在下级只读。生成个人流程时，服务端复制节点及其父子关系形成快照，之后修改或停用模板不会改变历史流程。

`GET /api/process-instances` 支持 `scope=mine|team` 和 `status=active|completed|all`。普通用户始终只能查询自己的流程；管理员可在当前组织范围查看团队流程。进度由必做节点计算。子节点只能在父节点完成后勾选；取消父节点会递归撤销已完成的下游节点，并通过 `reset_descendants` 返回撤销数量。

普通成员 `PATCH /api/process-templates/{id}` 成功后返回 `approval_required=true`，但不会更新正式模板；同一成员对同一模板重复提交时会更新原待审申请。管理员通过时要求申请的 `base_version` 仍等于正式模板版本，否则返回 `409`，避免旧申请覆盖新版本。

## 7. 会议沙盘

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/api/meetings` | 查询或创建单场会议；响应含直属签到名单 `attendance_users` 和当前子树协调名单 `coordination_users` |
| PATCH | `/api/meetings/{id}` | 更新会议信息或阶段 |
| POST | `/api/meetings/bulk-generate` | 根据预设周期批量生成 |
| PATCH | `/api/meetings/{id}/topics` | 设置本场会议主题 |
| POST | `/api/meetings/{id}/copy-agenda` | 沿用最近会议议题 |
| GET | `/api/meeting-topics` | 当前选中团队独立的议题类型与预设选项 |
| POST/DELETE | `/api/meeting-topic-types[/{id}]` | 管理员新增或停用一级议题分类 |
| POST | `/api/meeting-topic-options` | 管理员新增二级预设议题 |
| PATCH/DELETE | `/api/meeting-topic-options/{id}` | 管理员修改或停用二级预设议题 |
| POST | `/api/meetings/{id}/agenda-options` | 批量勾选二级预设议题并为每条指定 `owner_id` |
| POST | `/api/meetings/{id}/items` | 添加本场议题 |
| POST | `/api/meetings/{id}/items/reorder` | 提交完整议题 ID 顺序 |
| PATCH/DELETE | `/api/meeting-items/{id}` | 更新纪要或软删除议题 |
| POST | `/api/meeting-items/{id}/carry-forward` | 顺延到下一场可用会议 |
| POST | `/api/meetings/{id}/attendance` | 更新单人成员签到 |

会议阶段值：`draft`、`scheduled`、`in_progress`、`completed`、`archived`。后两种状态锁定议题和纪要。查询会议时会包含祖先组织会议并返回 `inherited=true` 与 `org_unit_name`；所有会议写接口仍要求当前路由直接拥有该会议组织访问权。

创建和更新会议可传 `start_time`，格式为 24 小时制 `HH:MM`。会议纪要邮件是否附带 Thank You 由前端生成时选择，不改变会议数据。

会议签到名单只接受当前选中组织层级的直属成员。议题责任人用于跨层协调，可从当前团队及其所有可访问下级团队成员中选择；服务端仍拒绝上级、兄弟或不可访问组织账号。

议题常用字段：

```json
{
  "type_id": 1,
  "title": "TOPTB 温控复盘",
  "detail": "讨论背景",
  "owner_id": 3,
  "duration_minutes": 15,
  "expected_output": "确认处理方案",
  "materials": "趋势图和报警日志"
}
```

## 8. 排班、红黑榜和 Thank You

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/api/machines` | 查询或新增当前选中团队的独立机台 |
| DELETE | `/api/machines/{id}` | 删除机台及其排班 |
| GET/POST | `/api/shifts` | 查询或批量新增排班；查询响应另含当前层级 `users` |
| DELETE | `/api/shifts/{id}` | 删除单条排班 |
| GET | `/api/dashboards/shifts` | 工时统计 |
| GET/POST | `/api/rules` | 红黑榜细则 |
| GET/POST | `/api/scores` | 积分明细 |
| PATCH | `/api/scores/{id}` | 管理员编辑当天积分 |
| GET | `/api/dashboards/red-black` | 月度、年度积分看板 |
| GET/POST | `/api/thank-you` | 查询或送出感谢 |
| PATCH/DELETE | `/api/thank-you/{id}` | 修改或删除允许操作的感谢 |
| GET | `/api/dashboards/thank-you` | 月度/年度 Thank You 排名 |

批量排班会先校验整批数据；同一用户同日重复班次或累计工时超过系统配置时整批返回 409，不进行部分写入。排班、签到和红黑榜的查询与写入都会在服务端校验相关账号属于当前选中组织的直接成员。Thank You 发送人可属于当前组织或其祖先组织，接收人可属于当前组织或其可访问下级；两者均继续校验对应业务参与开关。

管理员可在个人工作台调用三个 `/api/dashboards/*` 接口并追加 `user_id`，目标必须位于当前选中团队的可访问子树；普通用户传入该参数不会扩大范围。`GET /api/users/coordination` 返回管理员可用于工作台检查和上层会议责任人协调的当前子树账号。

`GET /api/thank-you` 的候选人返回当前层级及其可访问下级中纳入 Thank You 名单的账号。上层向下层送出的记录会同时出现在发送方当前层级和接收方直接层级；接收方排名会计入本层及祖先层级送入的感谢。兄弟团队不会进入候选列表，也不会互相展示或汇总。

`GET /api/scores` 支持 `from`、`to` 和 `user_id`。`red_black_show_black_points` 与 `red_black_show_black_details` 为管理员维护的布尔系统配置；普通用户的年度汇总和明细会在服务端按配置裁剪，管理员始终获得完整数据。

## 9. 链接、提醒和系统管理

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/api/links` | 查询或归档链接 |
| PATCH/DELETE | `/api/links/{id}` | 修改或软删除链接 |
| GET/POST | `/api/link-categories` | 链接分类 |
| GET | `/api/reminders` | 当前用户提醒 |
| PATCH | `/api/reminders/read` | 标记提醒已读 |
| GET | `/api/recycle-bin` | 回收站 |
| POST | `/api/recycle-bin/{id}/restore` | 恢复软删除记录 |
| DELETE | `/api/recycle-bin/{id}` | 永久删除回收记录 |
| GET/PATCH | `/api/settings` | 查询或更新系统配置；仅根管理员可以更改 SSO 配置 |
| GET | `/api/audit-logs` | 审计日志 |
| GET/POST | `/api/backups` | 查询或创建备份 |
| GET | `/api/backups/download?file=...` | 下载整库备份，仅根管理员 |
| POST | `/api/backups/verify` | 校验备份完整性 |
| POST | `/api/backups/restore` | 恢复指定备份，仅根管理员 |

`GET /api/me` 的 `permissions.canDownloadBackups` 和 `permissions.canRestoreBackups` 分别控制下载、整库恢复入口。两项都要求根管理员身份，服务端在操作时重新校验。普通管理员仍可查看、创建和校验备份。

## 10. 扩展 API 的检查项

新增接口时同时确认：

1. 路由是否映射到正确模块；
2. 服务端是否校验管理员、所有者或操作权限；
3. 输入类型、长度、枚举和日期是否合法；
4. SQL 是否使用参数绑定；
5. 写操作是否进入事务并记录审计日志；
6. 错误是否为用户可理解的中文；
7. 是否需要软删除、回收站和恢复能力；
8. 是否需要更新本文件及冒烟测试。

### 创建会议的参会人

`POST /api/meetings` 可传 `participant_user_ids`（非空正整数数组）。服务端去重并校验所有账号处于启用状态且直属当前选中组织，拒绝空名单、无效 ID、其他团队或下级团队账号。响应中的每场会议包含 `participant_user_ids`；省略参数的历史/批量调用返回 `null`，沿用当前团队签到口径。`POST /api/meetings/{id}/attendance` 拒绝指定名单外的账号，创建操作仍受 `meetings.create` 控制，普通成员也可为本团队受邀人代签到，乐捐相关字段限管理员修改。

### Thank You TOP3 内容分析

`GET /api/thank-you/insights?from=YYYY-MM-DD&to=YYYY-MM-DD&receiver_id=ID` 遵循 `thanks.view` 和组织访问检查，只返回当前组织直属、参与感谢榜单的 TOP3 接收者。发送者范围为当前及祖先组织，和榜单口径一致；日期范围不超过一年。`receiver_id` 可省略以读取 TOP3，指定非 TOP3 或其他团队成员返回 404。报告包含 `words`（关键词及提及记录数）、`thanks`、`summary`、原文 `examples`、UTC `generated_at` 和分析方法。只复用与当前原始记录指纹一致的缓存，不返回过期文字墙。

已有会议可由管理员点击“更新参会人”修改名单（PATCH `/api/meetings/{id}` 的 `participant_user_ids`）；至少一位当前团队有效成员。移除成员后，其原签到记录保留，但不计入当前名单统计。普通成员和管理员均可为当前团队本场受邀成员代签到（POST `/api/meetings/{id}/attendance`），普通成员不提交乐捐金额或收款状态，这些财务信息仅管理员可修改。上级继承会议、已结束或归档会议只读；管理员重新开启后可修改。访客不允许签到。Thank You TOP3 小心心展开关键词词云，以字号表示频率，悬停可查看提及次数；默认每周更新。

## 版本管理

以下接口以 `/api/releases/` 为前缀，使用本团队权限和 `X-Team-Org-Path`。读取结果含团队数据修订号 `serial`，PATCH 时带回，过期返回 409。

[SFDS 后台同步](SFDS.md)按团队更新本地数据。GET sfds 返回 `items`（含 requirements 树、requirementsReady、versions）、`sync`（last_attempt、last_success、error、stats）及 `serial`。GET trace 按目标或 feature 与可选 revision 返回已匹配的 `sfds` 数组。GET search 支持 SFDS 编号。所有查询复用版本查看权限。

POST fork、PATCH origin 可指定 `sfdsNo` 固定绑定，空字符串表示解除且不自动重绑；编辑时须传 `revision`。POST fork 或 target 有目标时可传 `sfdsNo` 与 `sfdsScope`（该特性的 SR 编号数组，空数组表示不带入自动 SR）。来源、目标及 SFDS 必须在当前团队，任何无效引用整笔回滚。

| 方法与路径 | 用途 |
|---|---|
| GET trunks | 需新增和编辑权限。返回本团队 trunks、直属上级 parent、可继承主干 available（仅 code、name）和 serial。根团队 parent 为空 |
| POST trunk | 需新增和编辑权限。带 serial、code、可选 name，新建本团队主干，返回 code 和 serial |
| POST inherit | 需新增和编辑权限。带 serial、parent（直属上级 ID）、codes（要跟随的完整主干编码数组，空数组停止全部继承）。返回 codes、updated、serial，保留本地覆盖和关联 |
| GET year?year=2028 | 1900 至 9999 的四位年份。返回 team、year、trunks、nodes、feature_plans、milestones、serial。主干的 test_plan 或 tested 任一落入该年即返回该节点，按各日期所属年份展示。特性按目标的 stamp 展示 |
| POST milestone | 新增日历标记。必填 serial、day（YYYY-MM-DD）、label（1 至 32 字）。可选 time（HH:MM，空为全天）、version（160 字以内）、note（300 字以内）。返回 id、serial |
| PATCH milestone | 在新增请求字段基础上带回 id，完整替换该标记。日期、时间、版本号、标签均相同的重复标记返回 409 |
| DELETE milestone | JSON 请求体包含 id、serial。软删除本团队的手动标记。以上标记写操作各需对应的新增、编辑或删除权限，修订号过期返回 409 |
| PATCH node | serial、id 整机节点 ID，可更新 version、status、pack_plan、packed、test_plan、tested；至少保留一个日期，已确认随包的节点不得清空 packed。返回 target、stamp、serial |
| PATCH ticket | serial、id 工单 ID（不是关联 ID），可更新 number、title、progress，共用工单保留所有关联；来源内同类型编号冲突返回 409 |
| POST fork | serial、origin 节点 ID、version、forked_at 实际拉出时间，可传 name、branch、subsystem；如填 time 特性转测、plan 计划合入、merged 实际合入，须有 target 节点 ID。可传 convert 空排期 ID 代替 version 和 time，另需删除权限 |
| POST target | serial、id 特性 ID、revision 子系统节点编码、target 目标 ID，可附 time、plan、merged；不覆盖已有目标 |
| PATCH origin | serial、id 特性 ID、可更新 name、branch、subsystem、origin 来源节点 ID、forked_at；实际拉出不得晚于任何已有实际合入时间 |
| GET template?kind=details | 六工作表模板，特性表末列为实际拉出；通过 plan 预览及确认导入 |
| GET calendar?from=2026-12-01&to=2027-01-15&trunk=B | 首尾日均计入，时段 1 到 168 天，trunk 可省略。返回主干列表 trunks、主干节点 nodes、特性排期 feature_plans、两类排期共同的前后最近日期 previous / next 和验证策略。两类版本各自按 stamp 筛选，特性可按来源或目标主干筛选；origin_stamp / target_stamp 为排期定位时间，不是实际拉出或合入时间 |
| GET calendar?year=2026 | 年度查询同样返回当前团队的分支列表 trunks，按两类版本各自的 stamp 所在年筛选 nodes 和 feature_plans。没有记录时返回空数组 |
| GET calendar?from=2026-11-01&to=2027-01-15&graph=1 | 附加 forks：按可见来源版本取本团队特性，含未排期特性及跨时段、跨主干目标。按 feature 聚合为分支，每个非空 route 是独立的目标记录；无目标时 route 为空。实际拉出用 forked_at，合入用 plan / merged，随包用 confirmed。按日期筛选的 feature_plans 不变。 |
| GET branches?id=节点ID | 当前团队从该节点拉出或排期至该节点的特性。已排期的关联同时返回 route、revision、feature_test_plan。同一特性多个版本分行显示，日历的 branches 按特性去重；图上拉出数量则按 forks 的 origin 和 feature 去重。 |
| GET package?id=节点ID&scope=plan&sub=子系统&page=1 | plan / actual / missing，子系统和页码可选，每页 12 条，工单数按范围去重 |
| GET search?q=关键字 | 跨年查节点、分支、子系统版本、SR 与问题单 |
| GET trace?id=交付记录ID 或 trace?feature=特性ID | 单个特性及其目标列表；指定交付记录另含该目标的工单、其他关联和 pairs，sr_link 与 issue_link 分别对应 links 内的记录 ID |
| GET template?kind=plan&sample=1 | Base64 单表「预计转测版本」示例，省略 sample 为空模板。默认 kind 为 plan，列序为版本号、转测时间，主干顶格，特性缩进 |
| GET template?kind=tickets&sample=1 | 独立工单关联模板或示例，列序为特性版本号、SR编号、问题单号、主干版本号、SR描述、问题单标题 |
| GET versions | 当前团队所有主干版本的轻量列表 versions，每项含 id、trunk、code、version、test_plan。不受图上时段限制，不查询特性。 |
| POST preset | 提交 serial 和有序 rows，每行含字符串 version、time 及布尔值 feature。主干行可附正整数 node_id，须与当前团队及「主干编码 / 版本号」一致；特性行不传 node_id，归入上一个主干。一次保存整批，返回首个主干的 target 和新 serial。冲突返回 409 |
| POST preview、apply | 文件或工单 JSON 两阶段导入。file 可附 kind 指定 plan 或 tickets。兼容旧三列、四列和六表明细，详见[约定与示例](RELEASES.md) |
| PATCH route、sr、strategy | 合入记录 id 和 confirmed（可附 planned 布尔值、plan、merged、feature_test_plan；日期显式传空字符串时清除，省略则保留）；SR 关联 id 和 strategy、verification、verified_node、delivery、evidence；添加策略 name |

## 四张地图

`GET /api/team-maps` 返回当前团队本层各地图的授权，`root` 表示当前账号是否为地图根管理员。下级授权只在切换到对应团队时生效。上层关联候选仅返回 `references` 中的编号、类型、团队名和标题；目标的 `goal_id` 只能关联上层目标，项目的 `goal_id`、`role_id` 和岗位的 `parent_role_id` 可关联本层或上层。页面入口读取 `/api/me` 的 `permissions.operations["team-maps"].view`，根管理员通过 `/api/team-maps/grants` 管理授权。详见[数据与接口](TEAM_MAPS.md#数据与接口)。
