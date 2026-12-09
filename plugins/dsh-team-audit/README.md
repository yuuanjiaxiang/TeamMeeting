# DSH Team Audit v0.4.1

自动读取已有电脑账号作为工号关联 TeamMeeting 成员，采集工程执行、规则 / Skills 哈希及实际验证证据。只采集，不修改工程代码、流程、规则或 Skills，不自动运行命令。看板展示出口趋势、可追溯改进建议和固定条件 A/B 对照。

## Windows 试用

1. 在 TeamMeeting 成员资料中填写正确工号，例如 `y00015916`，与 Windows 的 `USERNAME` 对应。
2. 从 AI 工程“接入插件”下载插件与接入配置，完全退出 DSH，在宿主插件管理器导入包内 tgz。需要 Node.js 24+，宿主版本范围见 package.json。
3. 双击包内 `setup/auto-connect.cmd` 选择工程根目录，然后启动 DSH。无需网段设置、新增环境变量或手工 Token。
4. 调用 `audit_status` 查看成员关联和上传状态，在 TeamMeeting 的 AI 工程页查看记录。

看板下载包自动带入当前服务地址，默认校验证书；仅在明确选择风险选项时跳过采集自签名验证。源码中的试点样例仍指向 `https://rs.sicarrier.com/api/ai-audit` 且保留其自签名设置，请优先使用看板生成的包。本机地址只能用于本机，其他电脑请从内网 HTTPS 域名下载。不会跟随重定向。

只读取 USERNAME（缺失则 USER）作为工号，匹配系统 employee_id；不以登录名兜底。IP 由服务端记录，不做网段准入。工号由客户端声明，不是强身份认证；采集不会获得网页登录或读取权限。

当前配置 schema_version 为2；不支持旧 Token / memberId 配置、旧协议或旧独立服务。默认配置与队列在用户目录 `.dsh-team-audit-v4`，旧版缓存保留且不会自动迁移。服务端与插件须一起更新。

## 采集与验证

只在导入时选定的工程内自动建立任务，不采集提示词、工具参数或正文。`audit_task_start` 可显式填写业务任务与 A/B 条件；`audit_progress` 声明阶段；`audit_snapshot` 记录候选、规则及 Skills 文件哈希。哈希不能证明模型实际遵循文件。

工具返回成功与实际验证通过分开记录。只有执行者明确调用时，`node bin/audit-run.mjs --session 会话ID --kind test --report 报告.json -- 程序 参数` 才运行指定命令；插件加载不会触发它。报告必须由本次命令新生成，包含测试集版本、逐用例预期/实际与结果，输出前先脱敏。可加 `--connection 配置路径` 选择工程配置。代码或能力文件变化后须重新验证，出口证据齐备自动通过，无需日常逐条审核。无报告时保持证据不足，不推测成功。

断网事件保留在 pending，收到逐事件确认后才删除。设备证明由插件自动保存，只授予采集写入，服务端保存哈希；不要分享缓存。工号变化且仍有旧队列时明确报错，不改写旧归属。

完整使用、报告口径及 A/B 说明见仓库 `docs/AI_AUDIT.md`。

## 打包与测试

Windows 在本目录运行 `npm pack`，生成的 `dsh-team-audit-0.4.1.tgz` 可通过宿主插件管理器导入；也可直接使用看板生成的接入包。宿主支持的引擎版本以 package.json 为准。

运行 `npm test`；真实 Cordis 框架测试需将 DSH_AUDIT_CORDIS 指向单独准备的框架 lib/index.js。测试环境提供 USERNAME 或 USER 工号，所有测试使用临时目录。后台实际集成测试位于仓库 scripts/ai_audit_*test.py。

TLS开发测试需要可用的openssl命令，在临时目录生成一次性测试证书和密钥；接入包与仓库不保存私钥。运行插件不依赖openssl命令。
