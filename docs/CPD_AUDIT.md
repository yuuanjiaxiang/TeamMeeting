# CPD 本地结果接入 TeamMeeting

此功能仅在 `feat/cpd-local-results`：从 TeamMeeting `main` 的 `acd6f78d52e922c1216893bd61d330fe2ef258d0` 建立分支，合入 AI 分支 `b032665909b4341673d2c49d0549efd784e47174` 的只读看板基础，保留主干流程、图库及反馈修复。未修改 main，也未修改上游 CPD 仓库。

## 对照的上游实现

项目：https://github.com/shunxee/bot-top-cpd-agent-dev-platform

固定参考提交：`1f310a4bbdce4402aa1182d2e31dca676e1740c5`。

- `workflow_runtime.py:Workflow.store/location/execute/finish_attempt/run_node/push` 写入和更新工作流状态。
- 每个环境 `data/workflows/<profile_id>/current.json` 指向当前工作流；旧工作流不会因 restart 删除。采集器扫描各历史目录，不依赖指针。
- 工作流 `state.json` 保存 `stages.word/develop/release`、`baseline`、`tested`、`deliveryCommit`。节点含 `status/skill/attempts`，尝试含 Unix 秒时间 `started/ended`、状态和可选 `tokens`。
- release 按 package → deploy → it 执行命令，命令失败抛异常，源码候选必须保持一致，完成后导出 `release/cpd-delivery.zip` 并写入 `tested`。落盘结果没有逐命令退出码 JSON 或逐用例断言 JSON；pipeline.log 是自由文本日志，不适合作为稳定结构化接口。
- 技能入口按上游相同查找顺序解析，内置同名技能优先于上传技能。只记录扫描时的入口哈希；不能反推过去尝试的精确技能版本。

## 本地结果与上报映射

| 上游来源 | 上报字段 | 展示/用途 |
| --- | --- | --- |
| 环境ID + 工作流目录名 | profile_id / workflow_id；组合成 task_id/run_id | 一个本地工作流对应一次任务执行 |
| stages 三节点状态 | stages[].name/status | Word、开发、出包部署进展 |
| attempts | attempts/completed_attempts/failed_attempts | 尝试及失败次数 |
| attempts.started/ended | started_at/ended_at/duration_ms | 已结束尝试的累计耗时，不估造仍运行耗时 |
| attempts.tokens | tokens/token_attempts | 已记录Token与覆盖数；缺失不补0 |
| 节点 skill 与入口文件 | skill/skill_sha256 | 当前可观察技能名称与文件变化 |
| baseline/tested/deliveryCommit | baseline_commit/tested_candidate/delivery_commit | 平台保存的基线、已测候选及交付提交 |
| 固定交付产物 | artifacts[].name/size/sha256 | 产物存在性及变更，不上传字节 |

新增事件 `cpd.workflow.snapshot`，复用统一事件外壳与 protocol 2 工号接入。首次观察生成 task.started，之后规范化结果变化才入队；重新回到旧状态仍产生新事件。序号、不可变事件、检查点保存在独立本地SQLite同一事务内，崩溃重启不跳过未确认事件。不同环境相同工作流目录名不会串任务。

TeamMeeting 在每次新快照更新 state_json.cpd，API附加 cpd_result。概览单独展示本期 CPD 完成/失败/待完成、累计尝试/Token/已结束耗时，遵循当前组织/本人权限、任务类型及UTC开始日时间窗。任务详情展示节点和候选/产物哈希；事件照常记录服务端来源IP。

## 结果边界

文件中的 running 状态可能在平台异常退出后保留；采集器在线心跳不代表CPD平台或Agent进程在线，不按PID猜测或篡改源状态。

“平台交付完成”需要三个节点done、tested有效且本地交付ZIP可观察；任一节点failed显示节点失败，其余待完成。记录是本机可修改的文件声明，不能当作独立签名CI证据。节点失败也可能是Agent、环境、澄清或候选变化，不直接称为某条IT用例失败。

采集器不产生 check.completed，不以自由文本解析通过，不将本地完成计入原有出口通过率。缺少结构化用例报告时原出口仍显示证据不足；改进建议指向补齐现有工具的报告产物，不要求看板人工逐条确认。CPD当前没有模型、测试集、分组、历史规则/Skills版本等完整A/B控制字段，因此不自动声称提效或创建虚假配对。

## 接入与运行

在 AI 工程 → 接入插件选择 CPD 本地结果，下载ZIP并解压。Linux在可读取平台结果的部署用户下执行：

```bash
python3 reporter.py --configure /path/to/cpd-platform
python3 -u reporter.py --watch
```

自定义平台数据目录时，首个命令追加 `--data-dir /actual/cpd-data`。Windows可用setup.cmd选择目录，然后start.cmd。依赖仅Python3.6+标准库，无需Node、DSH、pip安装或新增环境变量。平台只读访问，不启动业务命令。

身份是运行采集器的系统 USERNAME / USER，不是浏览器访问者。部署账号如root/service不等于成员工号时，须用正确工号账号运行采集器并授予必要读权限。不会猜测或自动创建用户。无网段准入，不授予登录态/读权限；IP只记录。TLS默认验证，下载时可显式选择仅采集请求跳过自签名校验；拒绝重定向，不改全局TLS。

缓存默认 `~/.cpd-team-audit/<绑定标识>/queue.db`。可配置独立cache目录；绑定含平台目录、实际数据目录、工号和端点，已有缓存不改绑。队列仅收到accepted_ids后删，断网且已有身份可继续入队。未知身份先登记，不写unassigned事件。源状态破损、符号链接或文件正变化时跳过并报告数量，下次扫描重试。

main仍不提供AI接口；试用应使用本分支的独立检出目录、端口和隔离数据库，不与正式main实例共写。停止采集器不影响CPD平台。部署和生产推广仍需现场验证。

## 验证

```bash
python scripts/ai_audit_cpd_test.py
# 可选，使用实际上游 Workflow.fresh/store 验证格式兼容：
python scripts/ai_audit_cpd_test.py --cpd-source /path/to/upstream-checkout
python scripts/ai_audit_preview.py --port 8013 --cpd-demo
```

测试覆盖只读/敏感字段过滤、实际HTTP上报、历史目录、去重、离线/重启确认、状态失败及恢复、工号绑定、IP、作用域和接入ZIP。不依赖运行OpenCode或真实业务流水线，不代表用户实际SLES/Windows、内网证书和生产平台已联调。

本次验证：17个隔离Python回归脚本（含CPD文件到HTTP及TLS/重定向测试）通过；DSH插件20项Node测试通过，包含真实Cordis加载；无浏览器UI逻辑测试和1920×1080/390×844实际浏览器检查通过。Python3.6语法检查通过，实际运行使用当前Python3.12；尚未在SLES3.6、用户Windows或真实内网CPD平台验证。

TLS自动测试依赖构建/开发机的openssl命令，证书与密钥只在测试临时目录生成并清理，仓库与下载包均不携带私钥文件。生产采集器仍只依赖Python标准库，不依赖openssl命令。
