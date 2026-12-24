# Team Loop 二次开发指南

[SFDS 定时同步](SFDS.md)由 `team_loop/sfds_worker.py` 调度。`star_sfds.py` 负责固定域名请求、翻页和字段提取，`release_sfds.py` 负责团队快照、历史保留和本地关联，`static/release-sfds.js` 展示清单。使用 `python scripts/sfds_smoke_test.py` 和 `node scripts/release_sfds_test.mjs` 验证模拟接口、定时刷新、完成跳过和清单筛选。

`src/releases/trunks.rs` 和兼容模块 `team_loop/release_trunks.py` 共用 `team_loop/sync_plans.sql` 维护主干和继承。只沿组织树中主动选择的直属上下级关系同步，在上级写事务内更新下级计划、修订号和审计记录。手动表单和导入器按实际变动的字段停止跟随。移动组织时清除旧继承关系。新增主干写入口也应调用 `propagate`，避免绕过下级同步。用 `python scripts/releases_smoke_test.py` 检查多级同步、独立改期、撤销和移动团队。

版本日历由 `static/release-calendar.js` 和 `release-calendar.css` 渲染。切换年份时通过 `src/releases.rs`（兼容实现为 `team_loop/release_calendar.py`） 一次读取全年转测和标记，按团队本地日期归组。日历内的版本预设复用原排期表单和接口，手动标签独立保存。运行 `node scripts/release_calendar_test.mjs` 检查闰年、跨年、同日转测优先显示和只读入口。

版本管理由 `static/releases.js` 按时段加载，`static/release-timeline.js` 负责横向分支图、日期计算和滑动。后端入口为 `src/releases.rs`，追溯查询在 `src/releases/details.rs`，预设和导入由 `team_loop/handlers/releases.py` 处理。兼容查询、Excel、校验和结构分别在 `release_queries.py`、`release_excel.py`、`release_import.py`、`release_schema.py`。`static/release-planning.js` 负责预设表单和导入提示。界面预设和缩进表共用主干与特性校验。独立工单表、排期表和旧版明细共用预览及整批提交，预设保存使用团队修订号校验。运行 `python scripts/releases_smoke_test.py`、`node scripts/release_planning_test.mjs` 和 `node scripts/release_timeline_test.mjs` 验证缺表修复、升级、版本预设、缩进导入、工单关联、团队隔离及横向排期。主干和特性转测时间分别保存，确认随包仍需实际出包和合入记录。详见[版本管理](RELEASES.md)。

手工拉出、目标登记和资料纠错在 `src/releases/edit.rs`（兼容实现为 `team_loop/release_flow.py`），接口统一按当前团队、记录 ID 和 `serial` 校验。主干节点编码和特性编号是导入引用，修改显示名称不得重建记录。显式清空手工表单日期不同于 Excel 空值跳过。用 `python scripts/releases_demo.py --showcase --port 8028` 在临时库验证多主干组合。

开发前先确认 [分支边界](BRANCHES.md)：团队管理维护在 `main`，AI 看板及采集插件维护在 `codex/ai-audit-dashboard`，不要在主干重新注册 AI 页面、路由、权限或建表初始化。

工作台统计与详情模块见 [DASHBOARD_SCOPE.md](DASHBOARD_SCOPE.md)。详情为原统计接口的可选字段，前端独立在 `static/dashboard-details.js`，不得用下级协调名单替换本级统计范围。

## 1. 技术栈与设计目标

Linux 使用 Rust 1.88+ 构建后端，Axum 和 Tokio 处理 HTTP，rusqlite 访问 SQLite。原生 HTML、CSS 和 JavaScript 继续直接发布。企业 SSO 登录与诊断、版本模板与导入、版本预设、旧库转换和服务管理仍依赖 Python 3.10+ 标准库。详见 [原生模块和兼容范围](RUST.md)。Windows 保留原有部署入口。

## 2. 项目结构

```text
TeamMeeting/
├─ Cargo.toml / Cargo.lock      # Rust 工具链要求与锁定依赖
├─ src/
│  ├─ main.rs / api.rs          # Axum 入口、路由、请求限制和事务
│  ├─ auth.rs / org.rs          # 认证、模块权限和组织范围
│  ├─ accounts.rs / types.rs    # 账号维护、批量调整、类型和参与名单
│  ├─ org_edit.rs / settings.rs # 组织维护、系统配置与 SSO 配置校验
│  ├─ processes.rs / processes/ # 流程模板、审批、执行快照与进度
│  ├─ releases.rs / releases/   # 版本年历、主干继承、版本维护、追溯
│  ├─ bootstrap.rs / schema.sql # 现有库检查和全新安装
│  ├─ db.rs / backup.rs         # SQLite 连接、快照和恢复
│  ├─ atlas.rs / atlas/         # 四张地图授权、查询与写入
│  ├─ meetings.rs / meetings/   # 参会人、议题库、批量安排、会议纪要
│  ├─ archive.rs                # 归档检索，复用 team_loop/archive.sql
│  ├─ thanks.rs / thanks/       # 感谢统计、词云与定时分析
│  └─ compat.rs                 # 本机 Python 兼容进程
├─ server.py                    # 兼容启动入口，仅组装并启动后端
├─ team_loop/
│  ├─ config.py                 # 路径、系统常量、权限初始值、并发参数
│  ├─ module_catalog.json       # 两端共用的模块目录
│  ├─ default_settings.json     # 两端共用的系统设置定义和初始值
│  ├─ common.py                 # 日期、JSON、密码、SQLite 连接等通用能力
│  ├─ database.py               # 表结构、幂等迁移、种子数据、备份基础能力
│  ├─ sso_http.py               # OAuth2/OIDC HTTPS 连接池与 Discovery 缓存
│  ├─ permissions.py            # 模块操作权限与日期过滤
│  ├─ http_server.py            # 有界线程 HTTP Server
│  ├─ handler.py                # 组合各业务 Handler Mixin
│  └─ handlers/
│     ├─ request.py             # HTTP 协议、静态资源、路由与组织访问基础
│     ├─ accounts.py            # 登录、SSO、用户类型、组织、用户和成员
│     ├─ collaboration.py       # 团队时刻、讨论区、早例会和流程中心
│     ├─ followup.py            # 早例会跟进标志、只读项目进展汇总
│     ├─ operations.py          # 红黑榜、会议、链接、排班和 Thank You
│     └─ system.py              # 回收站、归档、备份、配置和审计
├─ static/
│  ├─ index.html                # 页面骨架、表单、弹窗
│  ├─ app.js                    # 前端状态、渲染、接口调用、交互绑定
│  ├─ style.css                 # 基础样式、主题和响应式规则
│  ├─ ui.js / ui.css            # 确认、悬浮说明、表单报错和桌面布局
│  ├─ member-directory.js       # 仅筛选当前团队有权查看的名单
│  ├─ morning-followup.js       # 早例会筛选、草稿、进展汇总交互
│  ├─ morning-followup.css      # 跟进面板、汇总弹窗和导航避让样式
│  └─ vendor/                   # 本地化第三方静态资源
├─ scripts/
│  ├─ dev_server.py             # 文件监视与开发热更新
│  ├─ smoke_test.py             # 部署后的只读冒烟测试
│  ├─ process_flow_smoke_test.py # 流程模板、快照、权限与进度测试
│  ├─ sso_smoke_test.py         # OAuth2/OIDC 工号关联集成测试
│  ├─ forum_smoke_test.py       # 讨论区权限、回复、表情和回收测试
│  ├─ proxy_smoke_test.py       # 可信代理、真实 IP 和 Secure Cookie 测试
│  ├─ nginx_proxy.ps1           # Nginx 配置生成与生命周期管理
│  └─ db_snapshot.py            # SQLite 一致性快照
├─ deploy.ps1                   # 灰度、正式、回滚和状态管理
├─ start_*.bat / deploy_*.bat   # Windows 双击入口
├─ docs/                        # 用户、开发和运维文档
├─ skills/                      # 可分发的 Codex 项目 Skill
└─ data/                        # 数据库、备份、日志和发布快照，不进入 Git
```

## 3. 请求生命周期

1. 浏览器通过 `static/app.js` 的 `api()` 发起请求。
2. `src/main.rs` 解析路径、代理头和请求体限制，阻塞操作交给独立任务执行。
3. `src/api.rs` 选择原生处理函数。兼容功能经 `src/compat.rs` 和 `team_loop/compat.py` 进入原有权限与业务逻辑。
4. 原生业务接口在 SQLite 事务中校验范围并执行读写。四张地图使用独立的账号白名单。
5. 保存重要改动时在同一事务调用 `ctx.audit().log(...)`，兼容模块调用 `write_audit()`。
6. 返回 JSON 后前端更新 `state` 和对应视图。图片、文件下载和重定向按原协议返回。

业务异常使用 Rust 的 `Error` 或兼容层的 `AppError`。前端根据[项目基本原则](../README.md#项目基本原则)展示 `error` 字段。字段错误就地标注，需要用户持续对照的错误用 Alert，短暂的操作反馈用 Toast。

## 4. 前端组织方式

### 页面注册

新增一级模块时需要同步处理：

1. 在 `static/index.html` 增加 `<section id="module-key" class="page">`；
2. 在 `static/app.js` 的 `pages` 增加导航配置；
3. 为模块增加 `loadXxx()` 和 `renderXxx()`；
4. 在 `refreshPageData()` 的 loader 映射中注册；
5. 在 `team_loop/module_catalog.json`、初始类型权限、`src/api.rs` 与 `team_loop/handlers/request.py` 的 `module_for_path()` 中注册并更新新库基线。
6. 访客范围由数据库中的 `guest` 权限模板控制，不要另加前端硬编码白名单。

团队时刻是新增模块的完整参考：`team_moments` 与 `team_moment_images` 使用独立表，读取、写入和图片访问都通过当前选中组织精确过滤，不允许祖先记录向下透传。图片接口在 JSON 路由前单独输出二进制，但仍必须执行会话、模块和组织权限校验。由于原生 `<img>` 请求不会携带 `X-Team-Org-Path`，列表接口生成图片 URL 时必须附带已校验的组织路径，图片接口再按当前会话重新校验该路径；不要直接信任查询参数。修改该模块后运行 `python scripts/team_moments_smoke_test.py` 和组织范围测试。

### 状态与刷新

全局数据存放在 `state`。切换页面时会重新调用模块 loader，以获取最新数据。写操作完成后优先只刷新受影响模块；跨模块数据同步时使用 `refreshAll()`。

公共时间筛选由 `setDefaultDates()` 初始化为当月首日至今天，不要在单独页面重复覆盖。排班日期范围分别使用 `selectedShiftDate` 和 `selectedShiftEndDate`；月历重绘不得把用户选择的结束日期强制重置为开始日期。

所有来自用户或接口的文本在插入 HTML 字符串前必须经过 `escapeHtml()`。日期统一使用 `YYYY-MM-DD`，显示时使用 `shortDate()` 或 `shortDateTime()`。

### 表单与交互组件

新增或调整交互时，按[项目基本原则](../README.md#项目基本原则)选择提示组件和操作位置，评审时逐项核对三个检查点。简单表单可直接放在页内或使用 Modal，需要对照原页时用抽屉，复杂独立流程用新页面。确认操作要区分按钮旁的轻量确认（Popconfirm）和必须先处理的决策（Modal）。

- 绑定新表单时复用 `bindForm()` 或在统一的 `submit` 事件中处理；
- 动态生成的按钮使用事件委托，不要为每一行重复注册监听器；
- 所有按钮必须有明确的禁用、加载、成功或失败反馈。

### CSS

基础设计变量位于 `style.css` 顶部。新增样式应：

- 默认适配 Miro 主题，并检查其他主题的覆盖规则；
- 使用稳定的 grid/flex 约束，不依赖视口宽度缩放字体；
- 在 980px、720px 等已有断点检查布局；
- 长文本使用 `overflow-wrap: anywhere`；
- 表格或日历在窄屏提供滚动，不允许内容遮挡。

主界面固定使用 `body[data-theme="miro"]`，不再读取本地主题偏好。正文 14px、页面标题 26px、面板标题 18px；控件继承正文字号，小标签与辅助文字单独设定。侧栏导航纵向滚动，账户操作常驻。

### 交互与桌面回归

遵循 [README 中的交互原则](../README.md)。短操作成功后调用 `toast`。表单提交失败用 `showFormError` 在原表单显示原因，保留输入。补充说明使用 `data-tip`，图标按钮另写可读名称。局部确认调用 `await confirmAction(trigger, { title, detail, action })`。整库恢复等影响范围大的操作加 `modal: true`。从已有对话框发起的局部操作在按钮旁确认，按 Esc 优先关闭本次确认。

成员页在 1920×1080、浏览器 100% 缩放下每行六人。搜索按空格拆分关键词，全部匹配才显示。搜索结果不允许拖动或按键排序，清空筛选后恢复。编辑抽屉保留名单位置。跨团队会议的阶段、参会名单及签到在所属团队内操作，提供切换到有访问权限的所属团队的入口。

安装 Playwright 及 Chromium 后可运行下面的独立测试。脚本使用临时数据库和随机本机端口。支持用 `CHROMIUM_PATH` 指向已有 Chromium。

```bash
cargo build --locked
node scripts/member_directory_test.mjs
node scripts/meeting_participants_test.mjs
python3 scripts/desktop_ui_smoke_test.py
```

## 5. 后端开发约定

### 路由

新增接口先在 `src/api.rs` 按方法和路径匹配，并绑定对应权限。业务处理放在独立领域模块中。兼容代码保留在 `team_loop/handlers/`，避免给原生接口添加失败后重复写入的路径。

动态资源使用 `parts` 判断，并在转换 ID 前确认路径长度。对外错误使用清晰中文，不返回 SQL、文件路径或堆栈。

### 权限

每个写接口均需校验模块、操作权限以及资源归属。

- 仅管理员操作使用 `ctx.a.admin()?` 或 `self.require_admin()`。
- 当前用户与资源所有者判断：只能修改自己的内容；
- 模块操作权限：由统一路由权限层处理。

新增模块时应同时定义 `view/create/edit/delete` 的初始权限。用户类型可由管理员动态创建、改名和删除，业务代码不得依赖类型名称或固定类型 key。`guest` 是保留的只读模板，不能分配给账号，也不能获得写权限。管理员切换用户视图只影响前端展示，服务端仍识别管理员账号，因此危险操作必须有显式确认。

模块权限和业务参与资格不是同一概念。团队成员、早例会、红黑榜和 Thank You 使用 `user_types` 上独立的 `include_in_*` 字段；查询当前名单和创建新事实时均需在服务端校验。调整参与资格不得删除历史事项、积分或感谢记录。

用户类型与早例会事项采用乐观并发控制。前端更新时传 `expected_version`；服务端使用 `WHERE version=?` 原子更新，冲突返回 409 并要求客户端刷新。批量排班也必须先完成整批冲突校验再写入，避免部分成功。

登录会话持久化在 SQLite 中，只保存令牌摘要。新增认证功能时同时考虑超时、撤销、密码修改后的其他设备退出、失败次数锁定和 401 后前端自动回到登录视图。

企业 SSO 使用 OAuth2/OIDC Authorization Code + PKCE，可走 Issuer Discovery 或手动三端点。手动配置页按 OAuth2 认证地址、Access Token 地址、UserInfo 地址和应用凭据分组，但存储键继续使用 `sso_authorization_url/sso_token_url/sso_userinfo_url`，避免仅因文案调整破坏环境变量和既有数据库。授权、Token、UserInfo 和回调地址默认支持 HTTP 与 HTTPS；显式设置 `TEAM_LOOP_REQUIRE_HTTPS=1` 时拒绝非本机 HTTP 地址。`team_loop/sso_http.py` 按身份平台 Origin 维护有界 HTTP/1.1 Keep-Alive 连接池，Discovery 使用短缓存和单飞锁避免登录高峰重复握手；跨域重定向与 Token POST 重定向必须拒绝，不能把 Bearer Token 或 Client Secret 转发到未配置域名。state 只能使用一次，Client Secret 不得出现在公开设置、日志、Git 或前端源码中；密码型设置留空表示保留旧值。前端发起 SSO 时把当前 `/org/...` 路径和 `view` 模块放入 `return_to`，后端必须经过 `sanitize_sso_return_to()` 后绑定到 `sso_login_states`，回调不得直接信任浏览器或身份平台传回的跳转地址。登录成功和失败都通过已保存目标返回；用户无权访问原组织或模块时由现有组织与模块权限逻辑自动降级。`users.employee_id` 是 SSO 工号关联主键，首次登录先按工号关联已有用户；不存在时自动创建 `user_type=guest, classification_pending=1` 的只读账号，由管理员后续分类。`external_subject` 保存身份平台稳定主体。SSO 群组不得直接覆盖 `org_unit_id`，只更新 `suggested_org_unit_id/sso_groups_json/sso_last_login_at`；管理员确认团队后再清空建议。修改认证链路后运行 `python scripts\sso_smoke_test.py` 和 `python scripts\sso_pool_smoke_test.py`，验证业务映射、安全边界、连接复用和 Discovery 缓存。

组织层级由 `org_units` 构成树，业务接口通过 `organization_context()` 计算当前账号允许访问、当前路由实际可见、祖先透传和同根协作组织 ID。前端传入的 `X-Team-Org-Path` 只是选择意图，不能作为授权依据。人员型业务要区分“账号允许切换的组织”和“当前层级直接成员”：早例会、排班、签到与红黑榜统一使用 `organization_current_user_filter()`；Thank You 额外使用 `organization_descendant_user_filter()` 约束向下候选、使用 `organization_ancestor_user_filter()` 统计接收方获得的上层感谢；成员页等确需子树视图的功能才使用 `organization_user_filter()`。

成员拖动排序提交的必须是当前组织路由完整可见成员集合。`update_member_order()` 应复用 `organization_user_filter()` 校验，而不是拿全库有效成员作比较；响应也必须带当前组织上下文重新查询，保证拖动后前端不会突然混入其他团队。桌面拖动之外保留上移/下移操作，作为触屏与键盘回退。

组织数据必须先声明归属和传播方式，不能用一个“可见组织集合”同时决定读写：

- `selected.id`：当前选中组织；早例会、排班、签到和红黑榜通过 `organization_current_user_filter()` 只匹配该组织的直接成员；
- `visible_ids`：当前账号在所选路由下可查看的组织集合，只用于明确需要子树聚合的页面；
- `ancestor_ids/inherited_ids`：只用于明确允许向下透传的上级记录；当前仅会议和 `announcement` 团队公告；
- `collaboration_ids`：保留给明确声明的跨团队协作功能，不得默认用于人员名单；
- 上级会议和公告在下级只读，原记录的编辑、删除、置顶、签到和议题修改仍必须通过直接组织访问校验；公告回复和表情可在下级参与；
- 议题库、机台档案和团队时刻是团队自有资产，统一使用 `organization_current_entity_filter()`，不向祖先、后代或兄弟团队透传；
- 上层会议的议题责任人和管理员工作台检查属于协调操作，可使用 `organization_user_filter()` 覆盖当前可访问子树；签到、排班、积分、感谢和早例会名单不得因此扩大；
- Thank You 只允许从当前层级向当前或下级层级发送；发送方动态覆盖向下记录，接收方动态与排名覆盖来自本层及祖先层级的记录，兄弟组织必须保持隔离。

早例会多人协作采用轻量版本轮询，不轮询完整事项列表。`GET /api/morning-items/version` 由当天及上个工作日相关事项版本和当前人员顺序生成令牌；前端仅在令牌变化且没有活跃输入时刷新完整数据。编辑中只标记待刷新，防止定时更新覆盖未提交内容。管理员排序通过 `PATCH /api/morning-items/order` 提交当前层级完整早例会人员集合，服务端必须验证无遗漏、无越层账号。

早例会跟进功能放在独立的 `FollowupHandlerMixin` 和 `static/morning-followup.js`，通过注入现有 `state/api/render` 复用页面；不要为报表改写认证模块。`annotate_morning_followup()` 一次批量聚合根事项的手动更新日，避免逐事项查询。`morning_progress_report()` 用窗口查询获取截止日状态，先排序再排除最新已删除的记录，避免旧事项复活。当前没有新增表或权限键。

自动继承记录的创建时间、更新时间相同且初始版本为 1；手动更新使版本递增。跟进统计兼容旧记录中更新时间发生变化的情况，但不能把自动继承的时间当成人工更新。工作日只计算周一至周五；同一每日记录内的多次保存只计一条更新记录。清单草稿保留原 `expected_version`，版本冲突需由原写接口返回 409，禁止为了保存草稿强制更新版本。日期或组织变化后的迟到汇总响应必须丢弃。

部署端可能存在定制 SSO 适配。业务优化应保持 `handlers/accounts.py`、`sso_http.py`、认证设置和登录前端函数不变；共享文件只合并对应业务差异，不整文件覆盖远端。具体功能范围及合并清单见 [项目跟进说明](PROJECT_FOLLOWUP.md)。修改跟进功能后运行 `python scripts/morning_followup_smoke_test.py`，并验证筛选、草稿冲突和宽窄屏弹窗。

SSO 使用配置项 `sso_group_claim` 读取群组，`match_sso_org_unit()` 只返回明确匹配且最深的组织。匹配结果只能作为管理员建议，不允许在登录回调里迁移已有账号或历史记录；自动创建的新账号回落到根组织。登录完成后优先返回发起认证时保存的站内组织路径和模块；若账号无权访问，`organization_context()` 与 `switchPage()` 分别回落到账号正式组织和第一个可用模块。历史 `team_posts/meetings` 迁移必须使用 `scripts/migrate_org_data.py` 先预览、自动备份并输出回滚清单。修改组织范围或 SSO 群组映射后运行 `python scripts\organization_scope_smoke_test.py`、`python scripts\sso_smoke_test.py` 和 `python scripts\org_data_migration_test.py`。

公共域名必须通过本机 Nginx 代理。`TEAM_LOOP_TRUST_PROXY=1` 只允许回环地址代理提供 `X-Forwarded-For` 和 `X-Forwarded-Proto`，`TEAM_LOOP_REQUIRE_HTTPS=1` 拒绝没有可信 HTTPS 标记的登录及所有写请求。不要把开启可信代理的后端监听到公网。HTTPS 代理请求必须签发 `Secure` 会话 Cookie，并用转发后的真实 IP执行登录限流、会话记录和审计。修改该链路后运行 `python scripts\proxy_smoke_test.py`，确认显式启用 HTTPS 限制时直连 HTTP 登录返回 426，默认生产模式的 HTTP SSO 全流程通过。

团队讨论区的完整 Emoji 选择器和中文数据都放在 `static/vendor/emoji-picker-element/` 与 `static/vendor/emoji-picker-element-data/`。部署环境不得依赖 CDN；修改选择器后应在断网或仅局域网条件下验证表情分类、搜索、发送和再次点击撤销。

讨论主题采用软删除。主题作者可编辑、删除自己的内容，管理员可置顶、发布公告、标记已解决及从回收站恢复。公告分类和置顶能力必须在服务端校验；列表、详情、回复写入都必须排除已删除主题。修改论坛链路后运行 `python scripts\forum_smoke_test.py`，验证越权拦截、嵌套回复、任意 Emoji、删除隐藏与恢复后回复保留。

会议创建遵循 `meetings.create` 操作权限，不应写死为管理员；一级议题分类和二级预设议题按当前团队隔离，维护仍是管理员能力。创建会议后通过 `/api/meetings/{id}/agenda-options` 批量加入当前会议所属团队的预设议题并指定当前子树责任人。`link_meeting_topic()` 也必须校验会议与议题类型的 `org_unit_id` 相同，不能只依赖前端选项。`meetings.start_time` 使用 `HH:MM`，为空表示未指定开始时间。

流程中心的模板属于组织，当前团队可以读取祖先模板。所有已登录且拥有流程查看权限的成员都能在当前团队创建模板；非管理员只管理自己创建的模板，管理员管理当前团队全部模板，祖先模板始终只读。非管理员编辑模板时写入 `process_template_change_requests`，不得直接更新正式模板；管理员审批通过时必须在同一事务校验基线版本、替换正式节点、升级版本并关闭申请，版本不一致返回 `409`。管理员直接修改可立即生效。模板节点只允许引用排在自己之前的父节点；空父节点表示并行起点，同父节点的多个子节点表示树形分支。脑图编辑器不保存布局坐标，只是有序节点与 `parent_key` 的即时投影；选中节点后只显示该节点属性，添加子步骤继承选中节点，添加并行线创建空父节点。必做节点不能依赖可选节点。用户从模板生成流程时必须复制节点及父子关系快照，不能在查询时动态引用模板项，否则模板调整会改写历史执行事实。子节点完成前必须验证父节点已完成；取消父节点时应在同一事务递归撤销下游节点、重算流程状态并写审计日志。修改该模块后运行 `python scripts\process_flow_smoke_test.py`。

红黑榜黑榜可见性必须在服务端和前端同时执行。普通用户调用 `/api/scores` 或 `/api/dashboards/red-black` 时，服务端根据两个 `red_black_show_black_*` 配置裁剪结果；前端隐藏只用于管理员切换用户视图时保持一致体验，不能替代接口过滤。

### 数据写入

- 使用 SQL 参数绑定，禁止拼接用户输入；
- 多步写操作在一个事务中完成，Rust 使用 `TransactionBehavior::Immediate`。
- 删除历史业务数据优先软删除并进入回收站；
- 写操作应在同一事务内记录审计日志。
- 不在 API 中返回密码哈希、会话标识或完整敏感信息。

## 6. 数据库迁移

启动时由 `src/bootstrap.rs` 检查数据库。新库使用内置 SQL 创建，历史结构升级调用 `team_loop/database.py` 的 `init_db()`。迁移必须幂等，更新后按 [Rust 构建和回归](RUST.md) 生成并验证基线。

新增表使用 `CREATE TABLE IF NOT EXISTS`。为现有表增加字段使用：

```python
ensure_column(conn, "table_name", "column_name", "TEXT")
```

禁止在启动迁移中直接删除列、重建正式表或覆盖业务数据。需要数据转换时使用带条件的 `UPDATE`，确保重复执行不会改变已迁移数据。

修改数据库后至少验证：

```powershell
python server.py --migrate-only
python -m compileall -q server.py team_loop scripts
python scripts\organization_scope_smoke_test.py
```

数据库详细说明见 [DATABASE.md](DATABASE.md)。

## 7. 本地开发

推荐运行：

```powershell
python scripts\dev_server.py --host 127.0.0.1 --port 8000
```

它会监视 `src/`、`Cargo.toml`、`Cargo.lock`、`server.py`、`team_loop/`、`static/` 和 `previews/` 中的 Rust、SQL、Python、HTML、CSS、JavaScript、JSON 与词库文本文件。保存后后端自动重启，开发页面会轮询健康接口并刷新。

不要让开发服务连接正式数据库进行破坏性测试。复杂数据迁移和写操作应在灰度数据库上验证。

## 8. 验证清单

Linux 优先执行 [Rust 后端回归](RUST.md)。下列独立 Python 脚本用于验证兼容实现。

每次提交前运行：

```powershell
python -m compileall -q server.py team_loop scripts
node --check static\app.js
git diff --check
python scripts\process_flow_smoke_test.py
python scripts\sso_smoke_test.py
python scripts\sso_pool_smoke_test.py
python scripts\morning_retention_smoke_test.py
python scripts\forum_smoke_test.py
python scripts\team_moments_smoke_test.py
python scripts\proxy_smoke_test.py
python scripts\concurrency_smoke_test.py
```

功能验证至少覆盖：

- 管理员视图与用户视图；
- 至少两种自定义用户类型及不同操作权限；
- 批量调整账号类型，以及四类业务参与名单互相独立；
- 访客动态只读范围；
- 删除仍有用户的类型时必须被服务端阻止；
- 页面刷新与页面切换后的数据一致性；
- 2K、1080P 和桌面窄窗口；
- 写操作成功、失败、重复点击及空数据状态；
- 灰度迁移、健康检查和冒烟测试；
- 100 个并发混合请求无数据库锁错误，WAL 模式和数据库完整性检查正常。

安全与并发改动还应在灰度执行：

```powershell
python scripts\safety_feature_test.py --base-url http://127.0.0.1:8001 --database data\deploy\gray\weekly_team_gray.db
```

## 9. 并发与容量边界

当前运行时面向约 100 人同时在线、读取明显多于写入的团队协作场景：

- `BoundedThreadingHTTPServer` 默认最多处理 64 个活动请求，其余请求在监听队列等待，避免瞬时请求无限创建线程；
- SQLite 使用 WAL，让读取与单个写入可以并行；写入仍按 SQLite 规则串行；
- 每个请求使用独立连接，启用外键、15 秒 `busy_timeout` 和 `synchronous=NORMAL`；
- 会话最后访问时间最多每分钟更新一次，避免每个读取请求都产生写入；
- 图片、静态资源和备份采用流式或分块传输，业务数据库不能放在网络共享盘。

可通过环境变量调整：

```text
TEAM_LOOP_HTTP_MAX_WORKERS=64
TEAM_LOOP_HTTP_REQUEST_QUEUE_SIZE=256
TEAM_LOOP_SQLITE_BUSY_TIMEOUT_MS=15000
```

不应只为追求数字盲目增大线程数。调整后必须运行 `python scripts\concurrency_smoke_test.py`。如果实际出现持续批量写入、P95 明显超过 2 秒或频繁触发 busy timeout，应保持 HTTP/API 层不变，将数据库访问层迁移到 PostgreSQL，而不是继续放大 SQLite 锁等待。

## 10. 发布边界

开发完成后先执行灰度发布，在 8001 端口使用正式库快照验证。确认后再执行 `Promote`。不要把灰度数据库复制回正式数据库，也不要直接替换正在使用的 SQLite 文件。

完整流程见 [DEPLOYMENT.md](DEPLOYMENT.md)。

## 11. 100 人规模 Mock 数据

需要检查大列表、跨组织数据、滚动区域和 100 人并发场景时，先完成灰度部署，再执行：

```powershell
python scripts\seed_scale_mock.py --dry-run
python scripts\seed_scale_mock.py
```

脚本默认只写入 `data/deploy/gray/weekly_team_gray.db`，并拒绝不在 `gray` 目录且文件名不是 `*_gray.db` 的数据库。写入前会使用 SQLite Backup API 在灰度目录的 `mock_backups/` 下生成一致性备份。

默认行为如下：

- 保留现有真实账号和业务数据，补足到 100 个活跃账号；
- Mock 账号使用 `mock001` 起的固定命名，并服从现有用户类型、组织和业务参与开关；
- 生成跨日期、跨团队的成员、早例会、会议签到、排班、红黑榜、Thank You、论坛、链接、流程和团队时刻数据；
- Mock 业务标题或依据使用 `[MOCK]` 标识，机台使用 `MOCK-` 前缀；
- 使用固定随机种子，可重复执行；再次执行会清理上一批 Mock 业务数据后重建，不会持续累加；
- 写入后自动执行活跃人数、Thank You 每周上限、自我感谢、外键和 `PRAGMA quick_check` 校验。

可调整目标人数和随机种子：

```powershell
python scripts\seed_scale_mock.py --target-users 100 --seed 20260811
```

Mock 账号仅用于灰度体验，禁止把灰度数据库、`mock_backups/` 或统一测试密码提交到 Git，也禁止将生成后的灰度库提升或复制为正式数据库。重新执行 `deploy.ps1 -Action Gray` 会从正式库重新制作灰度快照，因此会清除此前生成的 Mock 数据；需要体验时应在灰度部署完成后最后执行本脚本。

### 补充版本管理与四张地图

仅用于从初始演示库生成的独立灰度环境。先用上面的脚本补足 100 人，确认只有初始演示账号和 98 个 Mock 账号活跃、每个团队至少有 10 位在册成员，且初始管理员为地图根管理员。指定实际使用的灰度库，例如：

```powershell
python scripts/seed_scale_modules.py --database data/deploy/gray/weekly_team_gray.db
python scripts/seed_scale_modules.py --database data/deploy/gray/weekly_team_gray.db --apply
```

第一条只在内存副本试跑。第二条先备份再用单个事务写入，不修改白名单。已有地图记录、非 `main` 主干、特性、工单或版本日历标记时会拒绝执行。原 `main` 节点保留，不要为重跑脚本删除业务记录。

验收时搜索 `B-F01`：B / V12 已随包，C / V12 已合入但未随包，2B / V13 计划合入。用有权限的账号打开四张地图，检查本层的 2 个目标、6 个项目、5 个岗位、每人 4 次评估及近 6 个月的团队活动。

# 性能与模块边界更新

2026-10-05：页面按模块注册和加载、请求调度、分页及新模块接入约束见 [PERFORMANCE.md](PERFORMANCE.md)。排班明细位于 `static/shift-workspace.js` / `.css`，讨论分页位于 `src/forum.rs`，缓存和后台维护位于 `src/assets.rs` 与 `src/main.rs`。新增功能优先在所属模块中实现；现存公共入口中的旧逻辑尚未全部迁出。

2026-10-06：会议日期多选在 `static/meeting-calendar-planner.js`，批量服务在 `src/meetings.rs`，通过单事务保证全成或全败。`POST /api/meetings/batch-agenda` 接收 `dates:[{date,meeting_id?}]`、`items:[{option_id,owner_id?}]`，沿用 meetings.create 权限，只操作当前团队的会议和预设，责任人遵循协调范围。已有议题不覆盖，新建草稿按日期/标题/创建人复用。运行 `python scripts/meeting_batch_smoke_test.py` 回归。

桌面适配集中在最后加载的 `static/responsive-desktop.css`，使用 CSS 视口断点，不检测物理屏幕或修改 zoom/font-size。测试 2560×1440、1920×1080、1536×864、1280×720 以及 1024×768；日历、流程图和表格只允许容器内滚动。`static/score-period.js` 独立处理红黑榜年月边界，运行 `node scripts/performance_ui_test.mjs` 验证闰年、无效月份、进展倒序和颜色合法性。


## 全页面响应式布局

桌面适配统一放在 `static/responsive-desktop.css`，在各模块样式之后加载。以 2560×1440 和 1920×1080、100% 浏览器缩放为基准，使用 CSS 视口宽度、`clamp()` 与 `minmax()` 调整内容区、侧栏、卡片和间距。不要设置全局 `zoom` 或通过 `transform: scale()` 缩放页面。浏览器缩放改变 CSS 视口后，应触发布局重排，并保留文字可读性。

桌面最小布局宽度 1000px，为 1024px 窗口的滚动条留出空间。至 1180px 保留紧凑侧栏，统计卡片采用两列，复杂分栏改为单列。更窄的窗口沿用最小宽度，允许横向滚动，不提供移动端导航、账户折叠或独立触屏表单。保留弹窗高度限制与浮层边界检测。

Linux 运行入口为 `deploy.sh` 和 `scripts/linux_service.py`，默认独立会话后台运行，所有运行状态、日志、源码发布快照与数据库备份放在数据目录。Linux 默认方案见 [LINUX_DEPLOYMENT.md](LINUX_DEPLOYMENT.md)；Windows 脚本保留兼容。验证运行 `python3 scripts/linux_service_smoke_test.py`，仅使用隔离临时目录。

Thank You 内容分析使用 `src/thanks/insights.rs` 和 `static/thanks-insights.js`，与兼容程序共用 `team_loop/thanks_keywords.txt`，不改变榜单的直属接收者及祖先发送者口径。关键词仅从原文提取，不请求外部模型。Linux 周任务由 `run_thanks_analysis.sh` 或 systemd timer 运行 `team-loop --thanks-analysis`，与 Web 服务共享数据目录；验证 `python3 scripts/thanks_insights_smoke_test.py`。小心心浮层必须关闭过期组织/身份/月份上下文，原文和关键词始终转义，详情浮层不能超出视口。

四张地图是团队成员页旁的授权工作区。地图权限独立于用户类型，并按账号、地图、组织和操作逐次检查。路由、表和回归入口见[四张地图](TEAM_MAPS.md)。
