# DSH 团队 AI 双 Loop 采集插件（内网试点版）

## v0.3.1 工号自动关联

Windows 双击 `auto-connect.cmd`，选择工程并重启 DSH。插件读取 USERNAME（例如 y00015916），自动匹配系统已有工号/登录账号并登记设备，不需要成员领取Token或填写环境变量。管理员在接入页一次配置可信来源范围；模式是内网工号声明，不代替强身份认证。完整行为见 [AI_AUDIT.md](../../docs/AI_AUDIT.md)。默认服务地址为 rs.sicarrier.com；其他地址可下载无凭证团队配置后导入。旧队列先用原配置补传，不能改写归属。

## v0.3 兼容手动接入

TeamMeeting“AI工程 → 接入插件”下载接入JSON，安装本插件后双击 `import-connection.cmd`，选择文件和允许采集的工程目录，重启DSH。需要可用的Node.js 24+，无需逐项填写环境变量。导入文件含个人凭证，不要共享或提交Git。

普通会话会在配置的工程内自动绑定；`audit_status` 查看连接和积压。文档任务请选择“文档修改”，不再要求编译或部署。出口模板由团队配置一次，验证齐备后自动通过，不需要逐任务人工审核。真实命令验证仍使用下文的audit-run包装器及结构化报告，不会从聊天回复推断通过。

当前功能、趋势口径、A/B控制条件和故障排查以 [AI_AUDIT.md](../../docs/AI_AUDIT.md) 为准。下面保留独立采集器和旧版手动接入的兼容说明，不代表仍必须使用环境变量或逐条人工评审。

## Team Loop 集成版

本目录由用户提供的 v0.1.0 源码扩展。集成部署请优先阅读工程的 [AI_AUDIT.md](../../docs/AI_AUDIT.md)，使用 Team Loop 的个人凭证及 `/api/ai-audit` endpoint，不需要启动下面的独立共享令牌服务。增强版支持逐用例 `cases` 报告和固定评测条件声明；不随仓库附带旧版 tgz，安装时使用本目录或重新打包。

下文及 `docs/TEST_REPORT.md` 中的上游版本/测试记录属于原包说明，不代表本次已验证你们远端二开版本。此次本地 Cordis 实机集成未执行。

本项目按 DeepSeek Harness 标准 Cordis 插件开发：`apply(ctx)`、`inject`、Standard Schema `Config`、`ctx.on`、`ctx.tools.register`、`ctx.effect`，并提供标准 `dsh.bundle` 安装包。零额外运行时依赖，无须编译前端或连接 GPU／模型服务／编译平台。

交付范围：DSH Host 侧采集插件、命令记录脚本、SQLite 内网采集服务、独立 Web 看板。**不是 DSH 内嵌侧栏**。Web/Desktop 的标准 Host 加载插件后可工作；若你们二开删除或更改了上游事件，需要调整适配层。

## 1. 版本与验证范围

- Node.js **24+**（服务端使用内置 `node:sqlite`）；Git 用于代码快照。
- 对照官方 `dsh-v0.2.2-rc.5`（提交 `9c2670d3bce5275e0d1610272958121af87787bb`）及 master 提交 `841f76d3c51966375ebed9b25512ebce4ac02079` 的接口实现。v0.2.1 另对照官方 `dsh-v0.2.2-alpha.2`（提交 `f3803c96974ad4a94195fb97e5c637e9c2a3afe3`），精确增加 `0.2.2-alpha.2`，不包含其他未经验证的 alpha 版本。
- 包内测试覆盖事件、持久化、重传、乱序、验收和真实子进程。可选 Cordis 运行时测试检验加载／卸载。
- **未在你们的 DSH 二开版本、真实内网、Windows 机器或整机环境完成联调**。Windows 已按跨平台 Node 写法实现，仍应先在测试 profile 验收。
- 不要为消除安装报错随意放宽 `engines.dsh`；先按 `docs/ACCEPTANCE.md` 验证当前版本事件，再改版本范围。

## 2. 启动看板（Windows PowerShell）

解压后进入本目录。现有 DSH 已提供 Node 的，可使用相应终端；先确认 `node --version` 为 24+。

```powershell
cd C:\tools\dsh-team-audit
$env:DSH_AUDIT_TOKEN = "替换为自己生成的至少24字符随机令牌"
node server/server.mjs
```

打开 **http://127.0.0.1:8790**，输入相同令牌。默认只监听本机，不会公开访问。

集中部署时，在看板服务器设置：

```powershell
$env:DSH_AUDIT_HOST = "0.0.0.0"
$env:DSH_AUDIT_PORT = "8790"
$env:DSH_AUDIT_SERVER_DATA = "D:\audit-data"
node server/server.mjs
```

各成员 endpoint 改成 `http://看板服务器IP:8790`。跨机器部署应放在内网 HTTPS 反向代理之后，配置访问范围；客户端使用 HTTPS 地址即可，默认验证证书。共享令牌只适合受控试点，正式运营应增加独立写入凭据、SSO 和人员权限。

Linux：使用 `export DSH_AUDIT_TOKEN='自己的随机令牌'` 后 `node server/server.mjs`。也可用 `npm start`；本项目自身不需要 `npm install`。

## 3. 安装标准 DSH 插件

DSH `0.2.2-alpha.2` 请安装 **v0.3.0**；旧 v0.2.0 包不会支持该版本。若提示缺失 `dsh-builtin-browser`，先按 [安装兼容性与恢复](docs/INSTALLATION.md) 处理客户端 profile，再安装本插件。

先在**启动 DSH 的同一终端**设置：

```powershell
$env:DSH_AUDIT_MEMBER = "member-01"
$env:DSH_AUDIT_ENDPOINT = "http://127.0.0.1:8790"
$env:DSH_AUDIT_TOKEN = "与服务端相同的令牌"
$env:DSH_AUDIT_WORKSPACE = "C:\work\RS"
```

工作目录必须是 Git 仓库根目录。缓存默认保存在用户目录 `.dsh-team-audit`，不放进源码仓库。多个项目同时运行时，各自设置不同 `DSH_AUDIT_CACHE`；插件与记录脚本必须使用相同配置。

从解压目录的父目录执行标准安装命令：

```powershell
dsh plugin --profile web add ./dsh-team-audit
dsh --profile web --dump-config
```

需要分发 tgz 时，在本目录重新打包后安装生成文件（旧版 tgz 不包含 Team Loop 增强）：

```powershell
npm pack
dsh plugin --profile web add ./dsh-team-audit-0.3.0.tgz
```

其中 `web` 应替换成你们实际使用的 profile。重启相同 profile 的 DSH；标准 Web 启动方式是 `dsh web --profile web`，你们桌面版使用原启动入口，但必须继承上面的环境变量。

需要设置规则／Skills 文件时，复制 `examples/profile.patch.yml` 并改成实际路径：

```powershell
dsh web --profile web --patch C:/tools/my-audit.patch.yml
```

这里只写相对仓库根目录的**具体文件路径**，不是目录或通配符。插件仅记录文件哈希，不上传内容。`configured_file_snapshot` 不表示实际加载或调用。

### 自签名 HTTPS 接入（v0.2.2）

上报地址直接配置为 `https://rs.sicarrier.com/api/ai-audit`，避免 HTTP 301。按当前内网试点需求，在 Windows 用户环境变量中设置 `DSH_AUDIT_TLS_REJECT_UNAUTHORIZED=0`，完全退出并重新启动 DSH。该开关只关闭采集器 HTTPS 请求的证书校验，不改变其他插件或整个 Node 进程的 TLS 设置。删除变量或改为 `1` 恢复校验；原缓存保留并在收到服务端确认后删除。

也可在插件配置中设置 `tlsRejectUnauthorized: false`（布尔值，不加引号），显式配置优先于环境变量。Token 仍只从 `DSH_AUDIT_TOKEN` 读取。配置示例见 `examples/teammeeting.patch.yml`，应用 patch 时保留自己的其他 config 字段。

上传失败现在记录脱敏错误码并保留 pending，同一错误连续发生时只提示一次；成功上传后记录发送数量。此开关不绕过凭证和成员校验，也不跟随重定向。

## 4. 在 DSH 中关联真实任务

可以直接告诉 AI：

> 调用 audit_task_start，把本次会话关联到任务 RS-EH-001，标题“EH 错误信息重复修复”。分析和修改按原有流程进行。用 audit_progress 上报阶段、阻塞和下一步；每次验证前后调用 audit_snapshot。编译测试使用 audit-run 脚本包装原命令。不得修改独立验收脚本或降低断言。

插件注册三个工具：

| 工具 | 作用 | 证据级别 |
|---|---|---|
| `audit_task_start` | 绑定会话、任务，返回 session_id／run_id | 任务元数据为声明 |
| `audit_progress` | 阶段、阻塞、下一步 | AI 自述；done 不代表验收 |
| `audit_snapshot` | 当前候选代码哈希、规则／Skills 文件哈希 | 观察到的文件快照 |

未绑定的会话不会上传。一个会话同一时间只关联一个任务；同任务再次绑定恢复原 run。为新评测运行创建新会话。不要在仍执行中的会话里切换任务。

自动监听 `tools/result`、`agent/status`、`session/event`。只保存工具名、调用 ID、是否错误、模型消息用量等白名单元数据，不采集提示词、思维链、源码、工具参数／输出。任务标题、阻塞和下一步是明确填写的文本，也会上传，请勿填写密码或敏感原文。

## 5. 记录编译、部署、独立测试

普通工具结果只能证明“工具返回”，不会推测“已编译成功”。需要明确结果时，通过原有终端工具调用包装脚本：

```powershell
node C:/tools/dsh-team-audit/bin/audit-run.mjs --session <工具返回的session_id> --kind build -- cmake --build build
```

部署同理，将 kind 改为 `deploy`，后面使用原有部署程序。脚本本身不新增 DSH 权限，也不自动执行部署；通过 DSH 终端调用时仍应遵守现有审批流程。部署退出码 0 只标记“部署命令成功”，实际目标版本另行确认。

测试示例：

```powershell
node C:/tools/dsh-team-audit/bin/audit-run.mjs --session <session_id> --kind test --report C:/audit-reports/run-001.json -- python C:/independent-tests/eh_suite.py --report C:/audit-reports/run-001.json
```

要求实际测试程序生成如下结构的报告（可编写适配脚本转换已有测试报告）：

```json
{"suite_version":"EH-independent-v1","passed":12,"failed":0,"not_run":0,"skipped":0}
```

**示例 JSON 仅说明协议，不是测试结果；不能复制它来证明真实任务通过。** 报告必须由本次测试生成，开始前不能已经存在，建议每次使用新路径。报告放到源码仓库之外；编译产物应正确配置 `.gitignore`，否则会改变候选快照。

仅当命令退出码为 0、报告有效、用例数非零、失败／未执行／跳过均为零、执行前后代码快照一致时，记录 `passed`。没有结构化报告则记录未通过出口，不会把退出码 0 当作测试通过。

命令脚本仅保存摘要，不保存完整命令参数、输出或报告原文。现有命令输出仍显示在终端。

## 6. 规则与 Skills 的第二个 Loop

每道问题、每个方案、每次重复运行新建会话。绑定时增加：

```json
{
  "task_id":"EVAL-EH-001-new-r1",
  "title":"EH 异常上报修复评测",
  "evaluation_id":"EH-eval-20261130",
  "case_id":"EH-001",
  "variant":"new-r1",
  "rules_version":"rules-v2",
  "skills_version":"eh-repair-v3"
}
```

用相同问题、相同起始代码、环境、模型部署及独立用例比较 old/new；重复运行使用不同 run，并在 variant 标识 r1/r2。看板按评测问题展示编译、测试及人工结论，供逐项对照。**本版不自动创建工作副本、调度评测、执行 A/B 实验或判断版本发布，也不声称 Skill 确实被加载。** 这些由现有 DSH 流程执行，插件负责记录。

独立验收脚本应放在修复工作副本之外，并通过系统权限或执行环境隔离保护；单靠本插件无法阻止有同账户文件权限的 AI 改写文件。

## 7. 看板与出口

- 总览：已采集任务执行数（run，不是去重需求数）、人工验收通过、阻塞自述、需重新验收。
- 成员页：成员、任务、阶段、阻塞／下一步、当前候选编译测试、人工结论。
- 详情：候选代码、逐轮检查与时间线。
- 能力页：评测批次、问题、old/new、规则与 Skills 版本、逐题结果。
- 人工验收：当前候选的编译命令和独立测试通过后，评审人确认范围、环境及回归完整性，再点击验收。它不是自动合入。
- 新代码快照产生后，旧候选的验收显示需重新验证。**插件没有持续监视所有文件，因此客户端尚未记录的新修改不会立即显示**；必须在验收前、变更后及时调用 `audit_snapshot`。

候选哈希覆盖 Git 跟踪及非忽略的未跟踪文件、文件内容和执行位。Git 忽略的依赖、二进制、子模块、外部配置等不被完整描述；环境指纹仍需人工记录。遇到子模块、符号链接或超过 100 MiB 时快照失败并阻断通过，不静默生成不完整候选。

请求 `assistant/attempt` 只记录“未形成消息的尝试”，可能是取消或重试，不等于服务故障。本版不计算首 Token 延迟、GPU 利用率、纯模型耗时或节省人时。

## 8. 测试与运维

```powershell
npm test
```

无需下载依赖即可执行基础测试。可选真实 Cordis 加载测试：准备独立测试目录安装 `@deepseek-ai/cordis@4.1.0`，将其 `lib/index.js` 绝对路径设置到 `DSH_AUDIT_CORDIS` 后再次执行测试。

缓存使用单事件原子文件、单调序号和批量确认；请求失败留存，默认每 10 秒重试。服务端以 event_id 去重，SQLite 持久化。监听失败只写一次通用日志，不应打断开发。缓存没有自动淘汰，避免悄悄丢数据；需监控磁盘并定期归档服务端数据库。服务端数据库和客户端缓存包含成员任务信息，应限制目录权限。

同一 run 的客户端事件支持乱序重排；未知会话／丢失缓存不会自动重建历史。短期试点使用共享访问令牌，不具备防恶意伪造、可信身份签名或强制出口权限控制。正式使用应补充认证、可信执行器和不可修改的验收存储。

## 9. 官方接口依据

- [插件打包与安装](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.2-rc.5/docs/user/develop/basic/publish.md)
- [工具事件签名](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.2-rc.5/packages/core/tools/src/events.ts)
- [会话事件结构](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.2-rc.5/packages/core/session/src/types.ts)
- [Agent 生命周期事件](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.2-rc.5/packages/core/agent/src/runtime-types.ts)

工程全部逻辑为本交付编写；不包含 DSH 上游源码、模型权重和运行依赖安装包。
