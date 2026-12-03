# v0.3.1 自动工号接入

Windows 双击 `auto-connect.cmd`，选择工程，重启DSH即可读取USERNAME自动关联已有账号，无需成员领取Token。管理员在TeamMeeting接入页一次启用可信来源网段；匹配系统工号或登录账号，不自动建人或扩大权限。默认使用rs.sicarrier.com及当前自签名试点配置。其他部署可下载不含个人凭证的团队配置，再用import-connection.cmd导入。旧队列先使用原配置补传。

# v0.3 接入入口

新试用优先在 TeamMeeting“AI工程 → 接入插件”下载配置JSON，安装v0.3.0后双击 `import-connection.cmd` 导入，选择工程并重启。普通会话自动绑定，`audit_status` 查看连接。完整行为以工程 `docs/AI_AUDIT.md` 为准。以下为旧版故障修复记录和高级手动接入方式。

# DSH 0.2.2-alpha.2 安装修复

## 采集插件 v0.2.2

v0.2.0 的 `engines.dsh` 仅声明 rc.5 和 alpha.3 两个较新基线，宿主 `0.2.2-alpha.2` 会拒绝安装。v0.2.1 精确加入 `0.2.2-alpha.2`，保留原有版本区间；不需要 `allow-version`，也不删除版本校验。

在 TeamMeeting 根目录安装（`web` 替换成实际 profile，桌面版通常为 `desktop`）：

```powershell
dsh --version
dsh plugin --profile web add ./plugins/dsh-team-audit
```

分发时先在插件目录执行 `npm pack`，然后安装生成的新包：

```powershell
dsh plugin --profile web add ./dsh-team-audit-0.2.2.tgz
```

重启同一个 profile，检查日志中的 `[team-audit] loaded`，再按 `ACCEPTANCE.md` 验证任务关联、事件上报和 Team Loop 凭证。安装成功不代表已在二开客户端完成全流程联调。

## 缺失的 dsh-builtin-browser

`dsh-builtin-browser` 不是本插件的依赖，本仓库也不包含它。这个错误来自客户端 profile 声明了一个没有安装的浏览器插件，更新采集插件不会自动修复它。

1. 完全退出 DSH。在报错或插件管理界面定位**实际使用的 profile** 的 `package.json`，先复制一份备份。
2. 若暂不需要此浏览器插件，仅从该文件的 `dsh.profile.bundles` 数组中删除字符串 `"dsh-builtin-browser"`，保留所有其他条目和合法 JSON 格式。此操作停用该浏览器插件，不会安装它；不要删除整个 profile、锁文件或 `node_modules`。
3. 若需要浏览器功能，在宿主插件管理器中选择明确支持 `0.2.2-alpha.2` 的浏览器插件版本并安装成功后再启用。当前未核实可用的兼容发布号，不建议安装 latest 或猜测版本。若依赖列表仍引用不兼容浏览器包，也需要通过宿主插件管理器移除或替换该依赖后再安装采集插件。
4. 不再出现缺包提示后，安装上面的采集插件 v0.2.2。使用新的 tgz，不能重用 v0.2.0 安装包。

若浏览器插件的具体版本必须使用更高 DSH，升级宿主到它声明支持的版本后再安装；不能通过修改采集插件的版本范围来改变浏览器插件的兼容要求。

## 本次验证

- 上游源码：`dsh-v0.2.2-alpha.2`，提交 `f3803c96974ad4a94195fb97e5c637e9c2a3afe3`。
- 核对 `tools.register` 的 `output` / `execute` 契约、Standard Schema 配置，以及 `tools/result`、`agent/status`、`session/event` 的签名和使用字段。
- 使用该版本声明的 `@deepseek-ai/cordis@4.0.6-alpha.1`、`@deepseek-ai/cosmokit@1.8.7-alpha.1` 执行测试：13 项通过、0 跳过。
- 真实 Cordis 验证配置加载、三个工具注册、三类事件监听、usage 白名单、卸载后停止采集；tools/sessions 使用测试替身，没有启动完整 DSH 桌面客户端。
- SemVer 校验：接受 `0.2.2-alpha.2`，拒绝相邻 `alpha.1` / `alpha.3`，原 rc.5 和 0.2.3-alpha.3 仍接受。
- 尚未在用户的 Windows 二开宿主或其 profile 中执行安装；浏览器插件本身未安装或验证。

## v0.2.2 自签名证书修复

Windows 用户环境变量：`DSH_AUDIT_ENDPOINT=https://rs.sicarrier.com/api/ai-audit`，`DSH_AUDIT_TLS_REJECT_UNAUTHORIZED=0`。完全退出客户端后更新插件，再启动。保留原来的 `DSH_AUDIT_CACHE`、凭证和成员 ID，旧 pending 自动参与重传。不设置进程全局的 `NODE_TLS_REJECT_UNAUTHORIZED`。插件配置也可使用布尔值 `tlsRejectUnauthorized: false`；配置值优先。

使用 alpha.2 对应 Cordis 运行时测试共 18 项通过，0 跳过。新增本地真实自签名 HTTPS 服务测试覆盖默认拒绝、显式跳过校验后上传及确认、不开启全局 TLS 绕过、不跟随 301、401 与无效确认保留缓存。未连接用户内网服务器，仍以现场服务端确认和看板记录为准。
