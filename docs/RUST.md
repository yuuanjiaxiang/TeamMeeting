# Team Loop 的 Rust 后端

Linux 默认启动 `team-loop`。浏览器继续使用现有地址、页面、Cookie 和 JSON 接口。SQLite 文件、组织层级和历史记录沿用原结构。完整应用仍需要 Python 3.10+。

## 哪些模块已经迁移

| 模块 | Rust 负责的功能 | 仍使用 Python 的功能 |
| --- | --- | --- |
| 服务与数据库 | Axum、静态资源、压缩、健康检查、新库初始化、当前库检查、备份、校验、下载、恢复 | 旧库结构转换、Linux 进程管理脚本 |
| 身份与系统 | 密码登录、会话、密码修改、组织与账号管理、成员资料、用户类型及权限、反馈、审计、提醒、回收站、系统设置 | 企业 SSO 登录、回调与诊断 |
| 四张地图 | 业务、组织、人才、氛围、白名单及账号保护、版本历史、上级引用和私密沟通 | 无 |
| 团队协作 | 团队时刻及图片、讨论与回复、链接、早例会、跟进汇总、排班、红黑榜、感谢、工作台统计、搜索归档、TOP3 词云与每周分析、流程模板、审批、流程实例 | 无 |
| 会议 | 创建与更新、参会人、代签到、议题库、纪要、跨月批量安排、批量生成、复制和顺延 | 无 |
| 版本管理 | 分支时间线、版本列表、年历与标记、主干维护与继承、特性分支、目标包、工单追溯、纠错、运行中补表 | 版本预设、模板下载、Excel/JSON 预览与导入 |

`src/api.rs` 按 HTTP 方法和路径选择处理函数。原生接口出错后直接返回错误。兼容请求通过标准输入输出交给本地 `team_loop/compat.py`，最多使用 4 个按需启动的进程，沿用原有权限判断，不额外监听端口。通信中断时不会自动重放写入，请核对实际结果后再提交。

只有以下接口会交给 Python 兼容进程，其余未注册路径直接返回 404。

- 企业登录使用 `GET /api/sso/login`、`GET /api/sso/callback`、`GET /api/auth/oauth/callback` 和 `POST /api/sso/diagnose`。Rust 校验并保存配置，配置变更或恢复备份后各进程在下一次请求时刷新缓存。
- 版本管理使用 `GET /api/releases/template`、`GET /api/releases/sfds`、`POST /api/releases/preset`、`POST /api/releases/preview` 和 `POST /api/releases/apply`。已有 STAR 快照的团队将 fork、target、origin、ticket、sr、trace、search 交给同一套 Python 匹配与校验逻辑，排期图仍由 Rust 读取。
- 配置 `TEAM_LOOP_SFDS_CONFIG` 时额外启动一个独立的本地同步进程，不开放新端口。文件配置可主动同步；共享登录方式通过授权用户访问本团队的 `/api/me` 唤醒。未配置时不启动。见 [STAR 配置](SFDS.md)。

## 构建与识别

Linux 源码构建需要 Rust 1.88+、Cargo、C 编译器和链接器。首次构建需要访问 Cargo 依赖源，缓存完整时可使用 `--offline`。

```bash
cargo build --release --locked
bash start_server.sh
curl -fsS http://127.0.0.1:8000/api/health
bash deployment_status.sh
```

健康接口的 `engine` 为 `rust`，`database` 为 `ok`。浏览器网络面板中可用 `X-Team-Engine` 查看每个接口的实现。直接运行二进制时，从仓库根目录启动 `target/release/team-loop --host 127.0.0.1 --port 8000`，保留同一版本的 `static/`、`team_loop/` 和 `server.py`。Linux 脚本和 systemd 的配置见 [部署说明](LINUX_DEPLOYMENT.md)。

每周分析由 systemd 定时器执行 `team-loop --thanks-analysis`。该命令只打开已有库，按团队、月份和年份分批更新缓存，数据库路径错误时会退出。手工验证可用 `bash run_thanks_analysis.sh`。

## 从旧版升级

1. 核对 `TEAM_LOOP_DATA_DIR`、`TEAM_LOOP_DB_PATH` 和 `TEAM_LOOP_BACKUP_DIR`。先保留独立可恢复的快照。未指定路径时使用项目下的 `data/weekly_team.db` 和 `data/backups/`。路径指向不存在的文件会被视为新安装。
2. 已有正式库可用 `bash deploy_gray.sh` 创建隔离副本，在 8001 端口核对角色、参会人、版本分支和图片。在测试机可用下面的自动化用例直接创建临时库。
3. 确认升级时按 [发布步骤](LINUX_DEPLOYMENT.md) 操作。提升只切换已测试的代码，升级当前正式库，保留灰度验证期间的正式写入。旧版本转换前保存的快照不会进入自动清理。
4. 仅切换运行程序时可以用 `TEAM_LOOP_BACKEND=python bash restart_server.sh`。切回 Rust 时执行 `TEAM_LOOP_BACKEND=rust bash restart_server.sh`。若当前发布路径仍指向不含 Rust 的历史版本，需要先提升新的发布快照。
5. `bash rollback_production.sh` 会回到上次提升前的代码和数据库时点。操作前先核对新增数据及备份。整库恢复与代码切换的影响不同，详见 [数据库与备份](DATABASE.md)。

## 开发和回归

`src/bootstrap.rs` 在新库中执行内置的 `src/schema.sql`。生成器只读取全新临时库的表结构和内置初始数据，密码盐值在每次初始化时随机生成。调整表结构时同时维护旧库迁移，执行 `python3 scripts/export_rust_schema.py`，核对新库 SQL、版本管理补表 SQL 和字段清单后重新编译。模块目录和配置默认值分别由两端共用的 `team_loop/module_catalog.json` 与 `team_loop/default_settings.json` 定义。只改数据或索引时，需在启动逻辑中显式增加幂等升级步骤。

```bash
cargo fmt --all -- --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo build --locked
cargo build --release --locked
export TEAM_LOOP_TEST_BIN="$PWD/target/release/team-loop"
python3 scripts/export_rust_schema.py --check
python3 scripts/rust_native_test.py
python3 scripts/rust_restore_test.py
python3 scripts/rust_restore_test.py --python
python3 scripts/rust_contract_test.py
python3 scripts/linux_service_smoke_test.py
for script in scripts/*test.mjs; do node "$script" || exit 1; done
```

原生测试会把服务的 Python 解释器指向不存在的文件，验证新库、当前库、账号与地图授权、设置回滚、流程审批、会议和运行中补表等原生接口。旧库升级测试会重新启用解释器。恢复测试覆盖已过保留期的快照、损坏关联、缺表、缺列、会话撤销、地图、年历和图片。HTTP 测试使用真实 Rust 监听端口及临时 SQLite 库，保留原有模拟身份提供方。可按模块执行 `python3 scripts/rust_contract_test.py team_maps releases`。
