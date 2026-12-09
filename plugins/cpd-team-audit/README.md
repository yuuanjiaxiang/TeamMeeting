# CPD 本地结果只读采集器 0.1.0

适配 shunxee/bot-top-cpd-agent-dev-platform 的 `1f310a4bbdce4402aa1182d2e31dca676e1740c5`：读取 `data/workflows/<数字环境ID>/<16位工作流ID>/state.json`，历史工作流也会扫描，不依赖 current.json。无需改动 CPD 平台、OpenCode 或业务工程，不安装第三方依赖。

## 接入

1. 在 TeamMeeting 的 AI 工程 → 接入插件选择“CPD 本地结果”，下载并解压接入包。工号须已经存在于系统成员资料。
2. 将采集包放在能访问 CPD 平台结果目录的电脑，推荐部署机使用同一普通用户。Python 3.6+（含 sqlite3、ssl）。Windows 双击 setup.cmd 选择 CPD 平台安装目录；Linux 执行：

   ```bash
   python3 reporter.py --configure /path/to/cpd-platform
   ```

   平台若使用自定义 CPD_DATA_DIR，在配置时追加 `--data-dir /actual/data`。配置保存在采集包的 connection.json，不修改平台配置。
3. Windows 双击 start.cmd 持续采集；Linux 执行 `python3 -u reporter.py --watch`，也可由现有进程管理器后台运行。只补传一次可执行 `python3 reporter.py`。关闭采集器不影响 CPD 平台。

读取现有 USERNAME，缺失时读取 USER，规范化后只匹配 TeamMeeting employee_id。CPD 平台是单人使用平台：采集身份是**运行采集器的系统账号**，不是浏览器访问者。若部署账号是 generic service/root 而非工号，必须由工号账号运行并配置可读权限；不会将服务器账号自动冒充为任意成员。不授予登录态或看板读取权限，不做网段校验；IP由TeamMeeting记录。

常规无需新增环境变量、手填 Token 或逐任务审批。凭据在首次接入自动生成，服务端只保存哈希。默认缓存为 `~/.cpd-team-audit/<绑定标识>/queue.db`；可用 `--cache 路径` 指定独立缓存。不同平台目录/工号/端点隔离；拒绝将已有缓存改绑到其他身份。缓存及connection.json不要提交仓库。

## 上报内容和口径

- 每个 CPD 工作流对应一个任务执行，数字环境ID和工作流ID共同构成外部标识。
- 状态变化生成 `cpd.workflow.snapshot`；内容相同不重复生成，源状态变化后再变回仍保留中间快照。入队与检查点同一SQLite事务提交。
- 三节点状态 pending/running/question/done/failed；尝试次数、已结束尝试耗时、可获得的Token累计。Token缺失显示未知，不补造。
- 规范化的基线、已测试候选、交付提交SHA；已选Skill名称及**扫描时当前入口文件哈希**。入口哈希不是执行时版本，也不证明模型读取或遵循了技能；附属脚本未纳入。
- 仅对固定交付产物记录文件名、大小和SHA256。不上报原始日志、Markdown/Word/PDF正文、提示词、问答、流水线命令、绝对路径、SSH信息或模型密钥，不读取平台SQLite配置。
- CPD三个节点done、tested存在且交付ZIP存在时显示“平台交付完成”；节点failed显示“节点失败”，其余显示“待完成”。这些是本地文件观察结果，不是独立可信CI证据。
- 上游没有逐命令退出码及逐用例断言JSON。采集器不解析自由文本日志推断通过、不伪造check.completed，也不会把平台交付完成计为现有出口通过率。A/B缺少模型/测试集/分组等条件时不生成改善结论。
- 断网首次尚无身份时不采集；已有绑定可在断网期间入队。收到逐事件accepted_ids才删除，重启保留队列。HTTP重定向拒绝，TLS默认校验；接入包可显式选择仅对采集请求关闭校验。
- 当前尝试详情只保留汇总，不采集无限增长日志。目录符号链接拒绝，单状态4MiB、单产物64MiB。源文件正被替换/不完整时跳过并在stderr/心跳报告计数，下次重试，不清队列。

这是独立只读采集进程，不是 DSH 宿主插件；无需在 CPD 平台安装 DSH/Node。仅在CPD适配分支部署，main不提供AI接口。
