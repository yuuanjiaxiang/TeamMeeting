# Team Loop

Team Loop 是面向技术项目团队的轻量协作与周例会系统。Linux 默认用 Rust（Axum、Tokio、rusqlite）提供 HTTP 服务，沿用 SQLite 和原生 HTML/CSS/JavaScript。企业 SSO 登录与诊断、版本预设和 Excel/JSON 导入仍通过本机 Python 进程运行。旧库升级和服务管理也需要 Python。Windows 保留 Python 服务。详见 [Rust 后端与迁移范围](docs/RUST.md)。

## 分支选择

本分支 `codex/rust-star-guest` 包含 [STAR 特性库](docs/SFDS.md)和可选的 [Linux 双机主备与恢复](docs/HA.md)。单机默认设置保持不变。双机部署使用本地 SQLite、受限 SSH 快照和 systemd，接管前须隔离原主机。

`main` 包含白板协作桌面界面、[四张地图](docs/TEAM_MAPS.md)及[版本管理](docs/RELEASES.md)。运行 `python scripts/releases_demo.py --showcase --port 8028` 可在[独立临时库](http://localhost:8028/org/ess?view=releases)体验五条并行主干、跨主干合入、工单追溯与纠错。不加 `--showcase` 则加载四条整机主干、48 个版本节点和 2,539 条交付记录。演示库不与正式服务共用。

AI 工程看板、DSH 采集插件、出口趋势和 A/B 对照独立维护在 `codex/ai-audit-dashboard`。部署前先确认分支，详见 [分支与部署边界](docs/BRANCHES.md)。

## 项目基本原则

### UI 提示组件

所有模块都按用户需要完成的动作选择组件。需求、设计和代码评审中写明组件名称，避免把所有提示统称为「弹窗」。

| 组件 | 何时使用 | 项目示例 |
| --- | --- | --- |
| **Tooltip（悬浮提示）** | 鼠标悬停或键盘聚焦时补充简短说明 | 解释版本日历上的圆点表示当天有多项安排 |
| **Toast（轻提示）** | 短暂反馈操作结果，自动消失，用户可以继续操作 | 保存后提示「转测时间已更新」 |
| **Alert（页内提醒）** | 在相关内容附近持续展示需要关注的提醒或错误 | 在导入预览中保留「第 8 行缺少转测时间」，方便对照修正 |
| **Modal（模态弹窗）** | 必须先作出决定才能继续，提供明确的确认和取消选项 | 彻底删除回收站记录前，说明删除对象和不可恢复的后果 |
| **Popconfirm（气泡确认）** | 在触发按钮旁确认影响有限、容易理解的操作 | 在话题的「删除」按钮旁确认是否移入回收站 |

### 操作放在哪里

- **弹窗（Modal）** 适合步骤少、可当场完成的简单操作，如新增一条日历标记，保存或取消后回到原处。
- **抽屉（Drawer）** 适合需要对照原页面的操作，如查看版本详情时保留分支图和当前时间位置。
- **新页面** 适合复杂、独立的多步流程，如批量导入时依次完成字段映射、错误核对和提交。

### 交互评审的三个检查点

1. **关键信息能否随时看到？** 必填条件写在字段旁，需修正的错误持续可见，避免只靠悬停或短暂提示传达。
2. **同一件事是否重复打断用户？** 保存成功用一次 Toast 即可。避免在弹窗上再叠弹窗，表单校验失败时保留已填内容并就地指出问题。
3. **用户能否预判确认的后果？** 写明操作对象、影响范围和能否撤销。按钮用「移入回收站」「彻底删除」等具体动作，并提供「取消」。

## 主要能力

- 「团队成员」旁的[四张地图](docs/TEAM_MAPS.md)将业务目标、岗位树、员工成长记录和团队氛围关联起来，仅对根管理员白名单开放。
- 可配置多级组织树、层级独立路由、上级安排向下透传、跨团队协作可见范围与 SSO 群组建议归属
- 团队成员支持按姓名、账号、岗位和技能组合搜索。编辑资料时可在侧边抽屉对照名单，清空搜索后可拖动或使用方向按钮排序。
- 用户类型、模块操作权限、独立业务参与名单与批量账号管理
- 个人工作台和跨日继承的早例会事项，已完成事项保留至下一个工作日回顾；管理员可只读切换查看下级成员工作台
- 悬浮式早例会成员导航、脑图式树形/并行流程模板、成员自主沉淀模板与依赖进度跟踪
- 早例会风险/逾期/待跟进筛选、未保存输入保护、按周或自定义时间生成项目进展汇总并导出 Markdown
- 会议沙盘、团队独立的两级预设议题、下级责任人协调、开始时间、弹窗签到、纪要与可选 Thank You 邮件模板
- 团队独立机台档案、白夜班月历排班、批量排班和工时统计
- 红黑榜细则、月度/年度积分看板、个人历史与黑榜可见性控制
- Thank You 感谢统计、TOP3 小心心关键词文字墙、每周定时内容分析，多人感谢与月度/年度排名，候选人支持可访问下级，排名按当前层级接收者统计
- 工作台统计详情弹窗与[组织数据口径说明](docs/DASHBOARD_SCOPE.md)，区分本级、下级可见和上级继承
- 常用链接归档、搜索、标签、质量和访问量管理
- 论坛式团队讨论区：主题分类、搜索排序、楼中回复、快捷回应、本地完整 Emoji、作者编辑删除与回收恢复
- 全局搜索、年度归档、审计日志、备份校验与恢复。系统管理页展示自动备份开关和最近一份已通过校验的备份时间及大小。
- 灰度发布、正式发布和数据库回滚
- 引导式企业 OAuth2/OIDC SSO 配置（授权码 + PKCE）、华为云 OneAccess 工号关联、连接池、自动建号、建议团队与管理员确认；未分类账号仅有访客只读权限
- Nginx HTTPS 反向代理、公共域名接入、可信代理真实 IP，以及可选的登录和写操作 HTTPS 校验

## Linux 后台启动

1. 安装 Rust 1.88+、Cargo、C 编译器和 Python 3.10+。在仓库根目录执行 `cargo build --release --locked`，首次构建需要访问依赖源或准备离线缓存。
2. 执行 `bash start_server.sh`。服务通过健康检查后在后台运行，关闭终端后仍继续运行。
3. 执行 `bash deployment_status.sh` 查看状态，`bash stop_server.sh` 停止，`bash restart_server.sh` 重启。
4. 默认监听 `127.0.0.1:8000`。访问 `/api/health` 核对 `engine` 为 `rust`。新安装请及时修改默认账号密码。

详见 [Linux 部署与后台运行](docs/LINUX_DEPLOYMENT.md)。开发测试可执行 `bash start_hot_server.sh`，同样后台运行；Windows 继续使用 `.bat` / `deploy.ps1`。

项目不依赖 pip 或 npm 安装。首次启动自动创建或迁移 `data/weekly_team.db`，日志与 PID 元数据在 `data/deploy/runtime/`。可通过 `TEAM_LOOP_PYTHON=/path/to/python3` 指定解释器。

后端默认启用 SQLite WAL、15 秒写锁等待和最多 64 个并发请求，按约 100 人同时在线的读多写少场景设计。数据库必须放在服务器本地磁盘，不能放在 SMB/NAS 共享目录。

## 文档入口

- [文档导航](docs/README.md)
- [Rust 后端、迁移范围与回退](docs/RUST.md)
- [使用手册](docs/USER_GUIDE.md)
- [Linux 部署与后台运行（默认）](docs/LINUX_DEPLOYMENT.md)
- [Windows 部署与运维（兼容）](docs/DEPLOYMENT.md)
- [二次开发指南](docs/DEVELOPMENT.md)
- [项目跟进功能与远端合并说明](docs/PROJECT_FOLLOWUP.md)
- [HTTP API 参考](docs/API.md)
- [企业 SSO 配置与登录流程](docs/SSO_LOGIN_FLOW.md)
- [数据库与备份](docs/DATABASE.md)
- [常见问题](docs/TROUBLESHOOTING.md)
- [本地业务知识库与 AI 问答接入](docs/KNOWLEDGE_BASE.md)
- [Team Loop 维护 Skill](skills/team-loop-maintainer/SKILL.md)

## 常用命令

```bash
# 默认 Linux 后台服务
bash start_server.sh
bash deployment_status.sh
bash restart_server.sh
bash stop_server.sh

# 开发热更新后台服务（先停止占用同端口的正式服务）
bash start_hot_server.sh
bash deploy.sh stop --env dev

# 迁移 / 灰度 / 正式提升 / 回滚
bash deploy.sh migrate
bash deploy_gray.sh
bash promote_production.sh
bash rollback_production.sh
```

正式环境默认使用 8000 端口，灰度环境默认使用 8001 端口。灰度数据库是正式数据库的一致性快照，灰度操作不会写回正式数据库。

公共域名部署默认使用 Linux Nginx 配置和 `scripts/nginx_proxy.sh`。正式服务监听 `127.0.0.1:8000`，由 Nginx 对外开放 80/443；命令、证书和后台服务配置见 [Linux 部署与后台运行](docs/LINUX_DEPLOYMENT.md)。Windows 的 PowerShell 脚本继续保留。

## 数据安全

业务数据库、备份、发布快照和运行日志都位于 `data/`，并由 `.gitignore` 排除。不要把真实数据库、导出的审计记录或包含员工信息的截图提交到 GitHub。
