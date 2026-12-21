# Team Loop 文档导航

Linux 默认运行 [Rust 后端](RUST.md)。请先查看 [Linux 部署与后台运行](LINUX_DEPLOYMENT.md) 或 [Windows 兼容部署](DEPLOYMENT.md)。

按使用角色选择文档：

| 读者 | 建议阅读顺序 |
| --- | --- |
| 普通成员 | [使用手册](USER_GUIDE.md) |
| 四张地图试用团队 | [分支选择](BRANCHES.md) → [白名单、岗位树与员工档案](TEAM_MAPS.md) |
| 版本交付与追溯 | [转测排期分支图、Excel 模板、跨主干验收和工单接口](RELEASES.md) |
| 管理员 | [使用手册](USER_GUIDE.md) → [部署与运维](DEPLOYMENT.md) → [数据库与备份](DATABASE.md) |
| 新开发者 | [二次开发指南](DEVELOPMENT.md) → [API 参考](API.md) → [数据库与备份](DATABASE.md) |
| 知识库建设者 | [本地业务知识库方案](KNOWLEDGE_BASE.md) → [二次开发指南](DEVELOPMENT.md) → [部署与运维](DEPLOYMENT.md) |
| AI/Codex 开发者 | [Team Loop 维护 Skill](../skills/team-loop-maintainer/SKILL.md) |

## 快速判断

- 选择提示组件、弹窗、抽屉或新页面时，先看[项目基本原则](../README.md#项目基本原则)。
- 不知道某个功能怎么操作：查 [使用手册](USER_GUIDE.md)。
- 需要在另一台 Windows 电脑部署：查 [部署与运维](DEPLOYMENT.md)。
- 需要增加页面、接口或权限：查 [二次开发指南](DEVELOPMENT.md)。
- 需要调用接口或排查请求：查 [API 参考](API.md)。
- 需要备份、恢复或理解表结构：查 [数据库与备份](DATABASE.md)。
- 需要建设内网 AI 问答与本地知识库：查 [本地业务知识库方案](KNOWLEDGE_BASE.md)。
- 服务打不开、邮件唤起失败或页面没更新：查 [常见问题](TROUBLESHOOTING.md)。

文档以当前检出的分支为准：`main` 为团队管理主干，`codex/ai-audit-dashboard` 另外包含 AI 看板与采集插件，详见 [分支与部署边界](BRANCHES.md)。功能变更时应同步更新相关文档。

## 安装项目 Skill

仓库内的 `skills/team-loop-maintainer` 可直接交给 Codex 读取，也可以复制到个人 Skill 目录：

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.codex\skills" | Out-Null
Copy-Item -Recurse -Force .\skills\team-loop-maintainer "$env:USERPROFILE\.codex\skills"
```

重启或刷新 Codex 后，通过 `$team-loop-maintainer` 调用。该 Skill 会要求开发者先读取项目文档、检查权限边界、执行灰度验证，并避免把业务数据库提交到 Git。
