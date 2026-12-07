# v0.4.1 工号接入

推荐从看板“接入插件”一次下载 ZIP，导入其中的 tgz，再双击 `setup/auto-connect.cmd` 选择工程。接入包已包含当前服务地址和任务类型，默认校验 TLS，不含个人凭证；无需手工配置环境变量。127.0.0.1 只适用于本机试用，部署到其他电脑请使用内网 HTTPS 地址。

插件只读采集，不修改工程、流程或 Skills，不启动编译/测试。`audit_status` 可核对只读模式。A/B 计划和改进草案只是下载文件，不会自动执行或安装。

系统成员先填正确 employee_id。Windows 完全退出 DSH 后安装新版插件，双击 auto-connect.cmd 选择工程，重启 DSH。无需配置网段、领取凭证或新增环境变量，读取现有 USERNAME（缺失则 USER）关联工号。

其他地址：在 TeamMeeting 的“接入插件”修改采集服务地址后下载接入包。也可用 `import-connection.cmd` 导入已有 JSON；Linux 在解压后的 `setup` 目录使用 `node bin/configure.mjs examples/teammeeting-auto.json 工程目录`。配置 schema_version 必须是2，identityMode 必须是 os-user。

默认配置与缓存分别是 ~/.dsh-team-audit-v4/connection-v2.json 和其 pending 子目录。看板接入包默认校验 TLS；源码内保留的历史内网示例沿用采集请求专用自签名策略，只用于该环境试用，不是生产建议。旧版配置、凭证和协议不兼容，旧队列不自动迁移；需要保留旧数据时升级前在旧部署补传。服务端和插件须同步升级。

在 audit_status 检查 identityReady、memberId、pending 和 last_error；IP 在接入页、采集状态和事件详情查看。代理未被现有配置识别时记录对端 IP，不因此阻止登记。

打包：在插件目录运行 npm pack，在宿主插件管理器导入生成的 tgz。引擎版本由 package.json 声明；Windows 若有文件占用须完全退出宿主再安装。
