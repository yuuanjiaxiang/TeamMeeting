# 分支与部署边界

## 分支用途

| 分支 | 内容 | 使用场景 |
| --- | --- | --- |
| `main` | 团队管理，包括早例会、排班、会议与纪要、Thank You、红黑榜、团队时刻、流程、组织权限与 SSO | 正式维护及常规部署 |
| `feat/cpd-local-results` | 最新主干业务基础 + AI 看板 + CPD 平台本地结果只读采集 | CPD 接入适配及隔离试用，见 [CPD_AUDIT.md](CPD_AUDIT.md) |
| `codex/ai-audit-dashboard` | 完整团队管理基础，加 AI 工程看板、DSH 只读采集插件、出口趋势、改进建议、A/B 对照与接入包 | AI 功能继续开发及隔离试用 |

本次拆分采用新增回退提交，不强制推送、不改写已有历史。原 AI 功能截至 `a8e0ecb` 的完整代码和插件保留在独立分支；主干不再注册 AI 页面、路由、权限目录或初始化入口。夹在相关提交之间的 Linux 部署、会议参会人、Thank You 词云、响应式适配仍保留。SSO 和知识库方案不属于本次移除范围。

AI 分支基于清理后的主干恢复功能，因此后续差异可以正常评审；重新合入主干必须另行确认，不要因同步其他功能而整分支误合入。

## 更新与独立试用

先检查 `git status -sb` 并保留本地修改。更新主干：

```bash
git fetch origin
git switch main
git pull --ff-only origin main
```

运行中的服务不要直接在同一目录切换分支。推荐另建检出目录试用 AI 分支：

```bash
git worktree add ../TeamMeeting-ai-audit codex/ai-audit-dashboard
cd ../TeamMeeting-ai-audit
python scripts/ai_audit_preview.py --port 8010
```

首次获取且本地没有该分支时，先执行 `git branch --track codex/ai-audit-dashboard origin/codex/ai-audit-dashboard`。已存在独立检出目录时复用，不重复创建。端口被占用时选择其他端口，不终止未知进程。

AI 演示仅监听本机并使用独立临时数据库；演示账号和数据只供本机测试。真实试点必须使用独立灰度副本，不能与主干实例共写正式数据库。插件接入配置指向对应 AI 服务地址；主干不再提供采集接口。

## 已部署环境的处理

- Git 分支更新不会自动替换运行中的发布快照。按 [Linux 部署](LINUX_DEPLOYMENT.md) 或 [Windows 部署](DEPLOYMENT.md) 重新生成灰度版本，验证后再正式部署。
- 回退只移除代码，不执行 `DROP TABLE`，不删除已采集数据、设备记录、备份或客户端待上传队列。已有 `ai_audit_*` 表可留在数据库中，主干不再使用它们；这也便于后续在隔离副本恢复 AI 功能。
- 指向主干的旧插件应停用，或改为批准的独立 AI 试点地址。不要删除 pending 来掩盖上报失败，也不要将正式数据自动复制到试点。
- 升级前备份。验证新库启动、带历史 AI 表的旧库启动、登录与权限、会议/早例会/排班等原模块，并确认主干没有 AI 页面或接口入口。
- 客户端缓存、Token、数据库、日志和发布包仍不进入 Git。详细 AI 文档与测试只存在于 AI 分支；主干使用自己的维护 Skill 和业务回归命令。

## 本次拆分验证

- 主干运行时代码与非 AI 基线 `5ff7073` 对照：原业务保持不变，仅增加对已注销模块权限的通用过滤，避免旧库把失效模块继续返回给页面；记录仍留在数据库。
- 临时旧库使用原 AI 版本建表并写入设备、执行、事件和模板，回退后重复初始化仍逐行保留；主干 AI 接口返回404，登录、权限及数据库完整性正常。新库及旧权限场景由 `python scripts/module_lifecycle_test.py` 回归。
- 流程、组织、SSO及连接池、早例会、HTTPS代理、会议参会人、100请求并发和按需加载回归通过；前端请求调度、会议纪要、参会人选择和工作台详情测试通过。
- 默认 Windows Python 3.14 的讨论区测试出现连接重置、Thank You 定时分析缺少 `tzdata`；同样代码在本机带时区库的 Python 3.12 通过，未改动上述业务实现或放宽断言。
- 当前 Windows 未提供 Bash，Linux 后台部署脚本未完成实机回归，不能据此声明 Linux 部署验证通过。代码拆分不代表远端服务已部署或重启。
