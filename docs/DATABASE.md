# 数据库、备份与恢复

## 跨机副本

[双机主备与离线恢复手册](HA.md)包含主备初始化、每日备份与跨机复制的区别、切换和回切。主备模式使用 `synchronous=FULL`，数据库旁的 `.ha` 目录保存本机角色、锁、校验副本和恢复前原库。该目录不可跨机复制，也不属于应用内备份下载范围。

## 并发连接策略

应用启动时将数据库切换到 WAL 模式，并设置 `wal_autocheckpoint=1000`。每个 HTTP 请求使用独立 SQLite 连接，单机连接启用外键、`synchronous=NORMAL` 和默认 15 秒忙等待。该组合适合约 100 人同时在线且读多写少的使用方式，但 SQLite 同一时刻仍只有一个写入者。

数据库、`-wal` 与 `-shm` 文件必须位于服务器本地磁盘。不要将正在运行的数据库放到 SMB、NAS、网盘同步目录或多台服务器共享目录。备份继续使用 SQLite Backup API，以获得包含 WAL 数据的一致性快照。

并发策略可通过 `TEAM_LOOP_SQLITE_BUSY_TIMEOUT_MS` 调整；修改后运行 `python scripts\concurrency_smoke_test.py`，确认 100 个混合请求无锁错误且 `PRAGMA quick_check` 返回 `ok`。

## 1. 数据文件

默认正式数据库：

```text
data/weekly_team.db
```

相关目录：

```text
data/backups/                         # 系统自动和手动备份
data/deploy/gray/weekly_team_gray.db  # 灰度数据库
data/deploy/backups/                  # 正式发布前快照
data/deploy/releases/                 # 代码发布快照
data/deploy/runtime/                  # 进程元数据和日志
```

这些内容均不应提交到 Git。

## 2. 表结构分组

### 用户与权限

| 表 | 用途 |
| --- | --- |
| `users` | 账号、姓名、角色、用户类型、密码哈希、认证来源、企业身份标识、SSO 建议组织、早例会顺序和启用状态 |
| `org_units` | 可配置组织树、路由标识、可见范围、默认用户类型与 SSO 群组映射 |
| `user_types` | 管理员自定义的用户类型、版本号、四类业务参与开关，以及保留的 `guest` 访客模板 |
| `module_permissions` | 用户类型对模块的查看、新增、修改、删除权限 |
| `members` | 与用户关联的成员画像、头像、标签、职责和排序 |
| `auth_sessions` | 持久化登录会话、设备摘要、最后活动时间、到期和撤销状态 |
| `login_attempts` | 按账号和来源地址统计失败次数及临时锁定时间 |
| `sso_login_states` | OAuth2/OIDC 登录的一次性 state 摘要、nonce、PKCE verifier、固定回调地址、安全站内回跳目标和有效期 |

`users.user_type` 必须指向一个启用的用户类型。系统账号由管理员直接分配非访客类型；SSO 自动创建的账号暂时使用 `guest`，并将 `users.classification_pending=1`。管理员单个或批量分配正式类型后，该标志自动清零。删除类型采用停用方式，且仅在没有有效用户引用时允许执行。`guest` 同时代表未登录访问与待分类 SSO 账号，服务端会强制其所有写权限和业务参与开关为关闭。

`users.employee_id` 保存工号并使用不区分大小写的唯一索引，是 SSO 与用户管理的业务关联键。企业身份使用 `users.auth_source='oidc'` 或 `'oauth2'`，并以唯一的 `external_subject=<provider>|<sub>` 保存稳定身份；工号变化时仍可通过主体识别用户，但发生工号冲突会拒绝登录。`suggested_org_unit_id` 保存最近一次 SSO 群组匹配出的建议组织，`sso_groups_json` 和 `sso_last_login_at` 用于管理员核对映射来源；登录本身不会修改现有 `org_unit_id`。管理员确认所属团队后清空建议字段。`sso_login_states.return_to` 只接受 `/` 或 `/org/...` 路径和白名单 `view` 参数，并与一次性 state 一起保存，防止开放重定向；登录成功或失败均使用该目标返回。登录事务成功或过期后会被清理；Client Secret 存在 `system_settings` 或进程环境变量中，API 永不回显明文。

`users.org_unit_id` 指向账号所属组织。`users.morning_sort_order` 保存账号在所属组织早例会中的显示顺序，索引 `idx_users_morning_order` 支持按组织稳定读取。`org_units.parent_id` 构成树，兄弟节点的 `slug` 唯一，完整路由由祖先 slug 组合生成。`visibility_mode` 为 `all/subtree/unit`；`sso_groups` 保存 JSON 数组。`team_posts.org_unit_id` 和 `meetings.org_unit_id` 记录内容创建时的组织上下文：会议和公告可向后代组织只读透传，写入仍以原组织为准。早例会、排班、签到和红黑榜通过关联用户的 `org_unit_id` 只匹配当前选中组织；Thank You 允许发送人的组织是接收人组织的祖先或同一组织，兄弟组织保持隔离。

组织调整不会隐式修改历史事实。需要将旧组织下的讨论或会议迁入新组织时，使用 `scripts/migrate_org_data.py`；脚本默认只预览，执行前创建 SQLite 备份，并记录逐行迁移清单供回滚。

`user_types.include_in_members/include_in_morning/include_in_rules/include_in_thanks` 控制当前名单展示与新业务数据写入，不删除历史事实。`user_types.version` 和 `morning_items.version` 用于乐观并发控制，更新语句必须同时匹配客户端读取到的版本号。早例会轻量 `version_token` 不单独持久化，而是由相关事项版本、更新时间、数量和当前人员顺序计算，避免每个轮询请求写数据库。

### 团队交流

| 表 | 用途 |
| --- | --- |
| `team_posts` | 团队讨论主题，包含分类、状态、标题、浏览量、置顶和软删除字段 |
| `team_moments` | 团队关键事件，包含组织、日期、分类、事迹和软删除字段 |
| `team_moment_images` | 团队时刻图片二进制、类型、文件名与顺序 |
| `team_post_replies` | 支持父子关系的楼中回复 |
| `team_post_reactions` | 主消息快捷回应 |
| `team_reply_reactions` | 回复快捷回应 |
| `member_posts` | 早期成员评论兼容数据 |

`team_posts.deleted_at` 与 `deleted_by` 用于主题软删除。回收站以 `team_post` 作为实体类型；恢复时只清空主题删除标记，彻底清除时由外键级联删除回复与回应。作者可以维护自己的主题，管理员承担公告、置顶和恢复治理职责。

团队时刻图片保存在 `team_moment_images.image_data`，因此数据库备份会同时包含图片，不会产生文件目录与数据库不一致的问题。`team_moments` 只在记录所属的当前团队展示，不向上级或下级透传；修改和删除同样要求当前路由直接选中该团队。回收站实体类型为 `team_moment`，彻底删除时图片由外键级联清理。

### 会议与早例会

| 表 | 用途 |
| --- | --- |
| `morning_items` | 每日事项、状态、优先级、风险、继承链和进展 |
| `meetings` | 会议日期、开始时间、主题、摘要、创建人和阶段 |
| `meeting_items` | 议题、纪要、负责人、时间盒、会前材料和顺延来源 |
| `meeting_topic_types` | 管理员按团队维护的一级议题分类和颜色，`org_unit_id` 标识归属 |
| `meeting_topic_options` | 隶属于一级分类的二级预设议题、周期和默认准备信息 |
| `meeting_topic_links` | 每场会议独立启用的议题类型 |
| `meeting_attendance` | 签到、乐捐金额和收款状态 |

### 流程中心

| 表 | 用途 |
| --- | --- |
| `process_templates` | 团队流程模板、说明、版本和停用状态 |
| `process_template_items` | 模板节点、父节点、必做标记和顺序 |
| `process_template_change_requests` | 成员模板修改申请、拟修改节点 JSON、基线版本、审批状态与意见 |
| `process_instances` | 用户从模板生成的个人流程、状态和截止日期 |
| `process_instance_items` | 个人流程的节点关系快照、勾选状态和完成人 |

`process_template_change_requests` 对同一模板、同一提交人只允许一条 `pending` 记录。通过审批时在同一事务中校验 `base_version`、更新模板、替换节点并关闭申请；驳回不会改动正式模板。历史审批记录保留用于审计。

`parent_item_id` 将流程组织为一棵树或由多棵树组成的森林：空值是并行起点，同一父节点的多个子节点是并行分支。生成个人流程时会复制模板项的标题、说明、必做标记、顺序和父子关系。`template_item_id` 只用于追溯来源并允许模板项删除后置空，流程执行不依赖模板当前内容。模板编辑只影响以后生成的流程；历史流程必须保持原快照。流程完成状态由必做项计算，写入节点、级联撤销下游节点和重算流程状态应在同一事务中完成。

### 业务看板

| 表 | 用途 |
| --- | --- |
| `red_black_rules` | 红黑榜细则 |
| `red_black_scores` | 个人红榜/黑榜积分事实 |
| `machines` | 按团队隔离的机台档案，`org_unit_id + name` 在团队内唯一 |
| `shifts` | 白班、夜班和工时 |
| `thank_you_votes` | Thank You 记录和事实依据 |
| `links` | 链接、标签、置顶、质量和访问量 |
| `link_categories` | 管理员维护的链接分类 |

`system_settings.red_black_show_black_points` 和 `red_black_show_black_details` 分别控制普通用户是否可见黑榜汇总及明细。它们只改变读取范围，不删除或改写历史积分事实。

### 系统治理

| 表 | 用途 |
| --- | --- |
| `system_settings` | 系统名称和业务参数 |
| `audit_logs` | 关键写操作审计 |
| `backups` | 备份文件及校验、恢复状态 |
| `recycle_bin` | 软删除记录索引 |
| `reminder_reads` | 用户提醒已读状态 |
| `schema_migrations` | 迁移兼容记录 |

## 3. 迁移机制

Linux 启动入口为 `src/bootstrap.rs`。新安装从内置的 `src/schema.sql` 在同目录临时文件内建库，随机生成初始密码盐值，校验后再发布文件。已存在的空文件或没有账号的库会触发启动错误。现有库通过 61 张表及字段清单和迁移标记检查时直接打开，不会重填已清理的示例数据。

旧库需要转换时，服务先用 SQLite Backup API 保存 `weekly_team_before_upgrade_*.db`，校验快照后才会调用 `server.py --migrate-only`。这类备份保留旧结构，恢复前需先在隔离目录升级副本。旧版迁移函数 `init_db()` 负责以下处理。

1. 创建不存在的表；
2. 通过 `ensure_column()` 增加缺少字段；
3. 执行幂等的数据兼容更新；
4. 写入默认配置、用户类型和示例基础数据（仅在对应数据为空时）。

旧库首次升级时会执行两项带迁移标记的受控表重建：为议题类型和机台补充 `org_unit_id`。旧议题库先归属根团队，再复制一份独立模板到尚无议题库的有效团队；旧机台根据既有排班人员所属团队拆分并重绑排班。迁移完成后分别使用团队内唯一约束，后续新增和查询均按当前团队过滤。正式升级前必须先备份，并在灰度库运行 `PRAGMA foreign_key_check`、组织范围测试和排班抽查。

验证迁移：

```powershell
python server.py --migrate-only
```

迁移代码必须允许重复执行。不要把 SQLite 数据库文件作为迁移载体提交到仓库。

## 4. 自动备份

Rust 后端启动后每分钟检查当天是否已自动备份。灰度进程关闭自动备份。保留期限只作用于自动备份，手工备份与旧库升级前快照需要单独管理。

- `backup_auto_enabled`：是否启用；
- `backup_retention_days`：自动备份保留天数，0 表示不自动清理。

备份使用 SQLite Backup API，而不是直接复制正在写入的数据库文件，因此可以获得一致性快照。

## 5. 备份校验

系统管理中的“校验”在只读连接中运行 `PRAGMA integrity_check` 和 `PRAGMA foreign_key_check`，检查 `team_loop/schema_columns.json` 列出的全部表与字段及根管理员。仍需在隔离环境中核对业务内容。

建议每月：

1. 创建最新手动备份；
2. 校验备份；
3. 在灰度或隔离目录恢复；
4. 登录并抽查用户、会议、早例会、排班和链接；
5. 记录演练时间和结果。

## 6. 一键恢复

仅根管理员可下载、恢复整库。恢复前请暂停其他写入程序和定时任务，确认磁盘可容纳恢复前快照和临时副本。Rust 服务在没有其他业务请求时独占恢复流程，繁忙时返回 503。

1. 以只读方式打开目标备份，复制到独立临时库，再次校验完整性、外键、表字段和根管理员身份。
2. 保存并校验当前数据库的手工备份，保留原始恢复文件。
3. 在临时库中撤销现有会话，清空待处理的 SSO 状态，记录恢复审计。
4. 校验临时库，通过 SQLite Backup API 一次写回。所有人重新登录并抽查关键业务。
5. 缺表、缺字段或根账号不一致时停止恢复。早期版本文件需复制到隔离目录，显式指定 `TEAM_LOOP_DATA_DIR`、`TEAM_LOOP_DB_PATH` 和 `TEAM_LOOP_BACKUP_DIR`，在副本上运行 `target/release/team-loop --migrate-only` 后复核。

每日快照只能恢复到快照时点。**同一块磁盘上的备份无法覆盖整盘损坏或整机丢失**。定期将已校验快照复制到有权限保护的独立存储，并在隔离环境中演练恢复。

## 7. 手工快照

```powershell
python scripts\db_snapshot.py `
  --source data\weekly_team.db `
  --target D:\TeamLoopBackup\weekly_team_20260712.db
```

目标目录应与服务器磁盘分离。不要使用资源管理器直接复制正在频繁写入的 SQLite 文件作为唯一备份方式。

## 8. 数据安全

- 密码以加盐哈希保存，会话令牌仅保存摘要；数据库仍包含员工和业务信息；
- 限制 `data/` 目录的 Windows 文件权限；
- 不把数据库放在公开共享目录；
- 不在截图、Issue 或日志中暴露账号、事实依据和审计详情；
- 对外提供服务前必须增加 HTTPS、访问控制和安全加固。

## 9. 灰度规模化数据

`scripts/seed_scale_mock.py` 用于在灰度数据库中构造 100 人规模的数据分布。它不是启动迁移，也不会由正式服务自动执行。

脚本使用以下边界避免污染真实数据：

- 仅允许数据库路径位于 `gray` 目录或文件名以 `_gray.db` 结尾；
- 通过 SQLite Backup API 在写入前创建快照；
- 真实账号不删除、不改密码，只补充 `mock###` 账号；
- 重建业务数据时只处理 `[MOCK]`、`MOCK-` 及 Mock 账号关联的数据；
- 所有模块写入在单个事务中完成，任何异常都会整体回滚；
- 结束时执行外键检查和 `quick_check`。

灰度发布会重建灰度数据库，因此正确顺序是“部署灰度 -> 生成 Mock -> 体验与压测”。不要把 Mock 灰度库作为生产备份或组织迁移数据源。

## 单场会议参会人名单

`meetings.participant_user_ids` 为可空 `TEXT`，保存经过当前团队账号验证的去重 ID JSON 数组。由 `ensure_column()` 幂等添加，现有会议为 `NULL`，继续按当前团队成员统计。新建会议提交指定名单时必须非空；名单随会议持久保存，不写入签到记录冒充出席。名单不会改变组织可见范围或议题负责人选择规则。

## Thank You 内容分析缓存

`thank_you_insights` 按 `(org_unit_id, period_from, period_to, receiver_id)` 保存 TOP3 月度/年度分析。`fingerprint` 基于经过组织/参与范围过滤的原始感谢内容和接收者名称；`report_json` 保存关键词、频次、摘要和原文示例，`generated_at` 为 UTC 时间。原始记录修改、删除、人员调组或参与范围改变后，只读取指纹一致的报告；不一致时即时重新分析。周任务在一个事务中刷新所有有效组织的月度和年度报告，数据库备份/回滚会一并包含缓存。

## 版本管理

`rel_sfds` 按团队和 SFDS 编号存放特性、需求树和详情完整标记。`rel_sfds_sync` 记录各团队上次尝试和成功时间、计数及脱敏错误。`rel_revision.sfds_no` 记录匹配结果，`sfds_manual` 锁定人工选择或解绑。`rel_route.sfds_scope` 是各目标的 SR 编号数组，NULL 表示未指定子集。`rel_ticket.sfds_auto` 和 `rel_link.sfds_auto` 标识自动导入数据，旧记录默认为人工维护。同步不存储 Cookie 和上游人员资料。网络查询完成后按团队原子提交，业务数据有变动时更新修订号并记录审计。

各子系统使用组织树的团队 ID。主干按 `(org, code)` 唯一，节点按 `(org, trunk, code)` 唯一。`rel_trunk.inherit_from` 记录选中的直属上级 ID。主干的 `follow_name` 及节点的 `follow_version`、`follow_pack_plan`、`follow_test_plan` 分别控制自动跟随。旧数据默认独立。同步保留本地节点 ID，撤销日期时仍保留引用，实际交付和工单始终在本团队内维护。

`rel_milestone` 仅存人工日历标记。按 `org, day, time, label, version` 对未删除记录建立唯一索引，空时间表示全天，`note` 为备注。删除时写入 `deleted_at`。年历直接读取现有主干、特性的转测时间，不复制排期。手动标记与正式排期共用团队修订号，修改标记只更新标记记录、修订号和审计日志。

实际拉出时间存入 `rel_feature.forked_at`，旧库增列后为 NULL，不由其他日期推断。单个目标的计划与实际合入分别存入 `rel_route.plan` 和 `rel_route.merged`。表单纠错按团队、修订号和主键更新原记录，不重建关联；修改共用工单时，`rel_link` 的验证及交付状态不变。

主干转测时间保存在 `rel_node.test_plan`，特性转测时间保存在 `rel_route.feature_test_plan`。同一特性版本可对应不同目标包，各自独立排期。旧关联升级后该字段留空，保留原有计划合入、实际合入和随包结果。主干排期查询依次取 `test_plan`、`tested`、`packed`、`pack_plan` 中第一项非空时间。特性排期按自己的日期筛选。

启动时由 `team_loop/release_schema.py` 增量创建 `rel_*` 表和索引，全部按组织 ID 隔离。`rel_trunk → rel_node` 定位整机节点。`rel_feature.origin` 指向来源，新排期中首次创建的特性以首次关联的主干节点为起点。`rel_revision → rel_route.target` 定位目标包。工单基本信息在 `rel_ticket`，每个关联及独立验证和交付状态在 `rel_link`。策略扩展保存在 `rel_strategy`。

`rel_pair` 的 `sr_link` 和 `issue_link` 分别引用同一团队、同一交付记录下的两条 `rel_link`。同一对关联只保存一次。启动或首次读取时自动补建新表。历史记录只保留已有的工单关联，系统不会推断同包内的所有 SR 和问题单都互有关联。

`rel_version` 保存并发写入所需的团队修订号。版本接口在开始业务事务前检查版本表和特性转测字段，缺失时加写锁补建。重建修订号表时为已有版本数据的团队生成新修订号，旧预览需重新提交。补建表结构无法找回丢失的业务数据，恢复时仍应使用完整备份。

## 四张地图与恢复

`atlas_authority` 固定根账号，`atlas_grants` 存储账号、组织和地图授权，`atlas_entries` 与 `atlas_versions` 保存业务记录及修订快照。旧版 `team_map_*` 表保留，不自动转换为员工档案。详见[数据与接口](TEAM_MAPS.md#数据与接口)。

整库备份包含授权和沟通记录。恢复会将白名单也恢复到备份时点；重新开放服务前应核对根账号、已撤销授权和组织范围。不含新表的旧备份须先在隔离副本中升级。升级只建立根账号绑定，不从旧用户类型批量授权。
