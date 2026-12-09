const statuses = { pending: '证据待补齐', ready: '出口通过', accepted: '人工已验收', rejected: '人工退回', stale: '历史评审已失效' };
const stages = { analysis: '分析', development: '开发', build: '编译', deploy: '部署', validation: '验证', review: '评审', blocked: '阻塞', done: '完成（自述）' };
const kinds = { build: '编译', deploy: '部署', test: '验证' };
const types = { software: '软件开发', document: '文档修改', diagnosis: '问题定位' };

export function createAiAudit({ api, state, escapeHtml: esc, toast, canOperate }) {
  const root = document.getElementById('ai-audit');
  let tab = 'overview', page = 1, keyword = '', days = 7, taskType = '', scope = '', current = null, generation = 0;
  let proposals = [], templates = [], experiments = [], selectedExperiment = '';
  const context = () => `${state.user?.id}|${state.organization?.selected?.id}`;
  const send = (path, method, data) => api(`/api/ai-audit/${path}`, { method, body: JSON.stringify(data) });
  const badge = r => `<span class="audit-badge ${r.exit_outcome === 'passed' ? 'accepted' : r.exit_outcome === 'failed' ? 'rejected' : 'pending'}">${{ passed: '出口通过', failed: '验证失败', unverified: '证据不足' }[r.exit_outcome] || '证据不足'}</span>`;
  const rate = n => n == null ? '—' : `${n}%`;
  const duration = n => n == null ? '—' : `${(n / 60000).toFixed(1)} 分钟`;
  const field = (label, name, value = '', area = false) => `<label>${label}${area ? `<textarea name="${name}" required maxlength="2000">${esc(value)}</textarea>` : `<input name="${name}" required maxlength="200" value="${esc(value)}">`}</label>`;
  function dialog(title, content) {
    root.querySelector('dialog')?.remove();
    const el = document.createElement('dialog'); el.className = 'audit-dialog';
    el.innerHTML = `<header><h2>${esc(title)}</h2><button type="button" class="secondary" data-audit="close" aria-label="关闭">×</button></header><div class="audit-dialog-body">${content}</div>`;
    root.append(el); el.addEventListener('close', () => { el.remove(); }); el.showModal();
  }
  function download(name, text, type = 'text/plain') {
    const url = URL.createObjectURL(new Blob([text], { type }));
    const a = document.createElement('a'); a.href = url; a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  const directionText = r => `${{ up: '观察到上升', down: '观察到下降', flat: '观察到持平', insufficient: '样本不足，暂不判方向' }[r.direction]}${r.delta_pp == null ? '' : ` · ${r.delta_pp > 0 ? '+' : ''}${r.delta_pp} 个百分点`}`;
  function toolbar() {
    return `<div class="audit-toolbar"><div class="audit-tabs" role="tablist">${Object.entries({ overview: '趋势与改进', runs: '任务执行', ab: 'A/B 对照', health: '采集状态' }).map(([key, name]) => `<button data-tab="${key}" class="${tab === key ? 'active' : ''}" role="tab" aria-selected="${tab === key}">${name}</button>`).join('')}</div><div>${state.user?.role === 'admin' ? '<button data-audit="templates" class="secondary">出口模板</button>' : ''}<button data-audit="clients">接入插件</button><button data-audit="refresh" class="secondary">刷新</button></div></div>`;
  }
  const cpdNames = { word: 'Word 转 Markdown', develop: 'CPD 开发', release: '出包 / 部署 / IT' };
  const cpdStatuses = { pending: '待执行', running: '执行中', question: '等待澄清', done: '完成', failed: '失败' };
  const cpdOutcomes = { completed: '平台交付完成', failed: '节点失败', pending: '待完成' };
  function cpdOverview(c) {
    if (!c?.runs) return '';
    return `<section class="audit-cpd"><h3>CPD 本地工作流 · 本期</h3><div class="audit-metrics">${[['工作流', c.runs], ['平台交付完成', c.completed], ['节点失败', c.failed], ['待完成', c.pending]].map(([label,value]) => `<div class="audit-metric"><small>${label}</small><strong>${value}</strong></div>`).join('')}</div><p class="audit-note">${c.attempts} 次节点尝试 · 已结束尝试累计 ${duration(c.duration_ms)} · 已记录 Token ${c.tokens ?? '未知'}。平台交付完成依据本地状态与产物，缺少逐用例报告时不计为出口通过；Token 可能仅覆盖部分尝试。</p></section>`;
  }
  function cpdDetail(r) {
    const c = r.state.cpd, value = r.cpd_result;
    if (!c || !value) return '';
    return `<section class="audit-cpd"><h3>CPD 本地结果 · ${esc(cpdOutcomes[value.outcome])}</h3><p>环境 ${esc(c.profile_id)} · 工作流 ${esc(c.workflow_id)}</p><p class="audit-note">${esc(value.notice)} 耗时仅累计已结束尝试；Token ${value.tokens_partial ? '覆盖不全' : '按已记录值累计'}。不读取原始日志或文档正文。</p><div class="audit-table-wrap"><table><thead><tr><th>节点 / 状态</th><th>尝试 / 失败</th><th>累计耗时 / Token</th><th>当前 Skill 入口</th></tr></thead><tbody>${c.stages.map(n => `<tr><td>${esc(cpdNames[n.name])}<small>${esc(cpdStatuses[n.status])}</small></td><td>${n.attempts} / ${n.failed_attempts}</td><td>${duration(n.duration_ms)}<small>Token ${n.tokens ?? '未知'} · ${n.token_attempts}/${n.attempts} 次尝试有记录</small></td><td>${esc(n.skill || '未记录')}<small><code>${esc(n.skill_sha256?.slice(0, 12) || '哈希未采集')}</code></small></td></tr>`).join('')}</tbody></table></div><details><summary>候选与产物哈希</summary>${c.stages.map(n => `<p>${esc(cpdNames[n.name])} Skill 入口：<code>${esc(n.skill_sha256 || '未采集')}</code></p>`).join('')}<p>基线 ${esc(c.baseline_commit || '未记录')}</p><p>平台已测候选 ${esc(c.tested_candidate || '未记录')}</p><p>交付提交 ${esc(c.delivery_commit || '未记录')}</p>${c.stages.flatMap(n => n.artifacts).map(f => `<p>${esc(f.name)} · ${f.size} bytes<br><code>${esc(f.sha256)}</code></p>`).join('')}</details><p class="audit-note">Skill 哈希是扫描时当前文件的哈希，不代表执行时版本或实际遵循情况。节点失败不能自动归因为 IT 用例失败。</p></section>`;
  }
  function overview(data) {
    const c = data.current, p = data.previous;
    const cards = [['出口通过率', rate(c.pass_rate), `上期 ${rate(p.pass_rate)} · 通过 ${c.passed} / 失败 ${c.failed}`], ['证据覆盖率', rate(c.coverage_rate), `${c.evaluated} / ${c.runs} 次执行可判定 · ${c.unverified} 次证据不足`], ['首次通过率', rate(c.first_pass_rate), `上期 ${rate(p.first_pass_rate)} · 返修中位数 ${c.median_retries ?? '—'}`], ['达出口历时中位数', duration(c.median_exit_ms), `上期 ${duration(p.median_exit_ms)} · 包含等待`]];
    proposals = data.improvements;
    return `<form data-form="filters" class="audit-search"><select name="days" aria-label="时间范围"><option value="7" ${days === 7 ? 'selected' : ''}>近7天 / 前7天</option><option value="30" ${days === 30 ? 'selected' : ''}>近30天 / 前30天</option></select><select name="task_type" aria-label="任务类型"><option value="">全部任务类型</option>${Object.entries(types).map(([k, v]) => `<option value="${k}" ${taskType === k ? 'selected' : ''}>${v}</option>`).join('')}</select><button class="secondary">查看</button></form>
      ${cpdOverview(data.cpd)}<div class="audit-metrics">${cards.map(([label, value, note]) => `<div class="audit-metric"><small>${label}</small><strong>${value}</strong><small>${note}</small></div>`).join('')}</div>
      <section class="audit-trend"><div class="audit-toolbar"><h3>出口趋势</h3><span class="audit-direction ${data.direction}">${directionText(data)}</span></div><div class="audit-legend"><span>本期</span><span>上期对应日</span><small>有效验证 ${c.evaluated} / ${p.evaluated} 次</small></div><div class="audit-bars" role="img" aria-label="每日出口通过率与上期对应日对照">${data.series.map((d, i) => { const prev = data.previous_series?.[i]; return `<div class="audit-day" title="${d.day}：${d.evaluated} 次有效验证，${d.unverified} 次证据不足；上期 ${prev?.day || ''}：${rate(prev?.pass_rate)}"><span>${rate(d.pass_rate)}</span><div class="audit-bar-pair"><div class="audit-bar-track previous"><i style="height:${prev?.pass_rate ?? 0}%"></i></div><div class="audit-bar-track"><i style="height:${d.pass_rate ?? 0}%"></i></div></div><small>${d.day.slice(5)}</small><small>n=${d.evaluated}</small></div>`; }).join('')}</div>${data.scope_changed ? '<p class="audit-warning">两期的模型、环境或出口口径有变化，趋势不能直接归因于流程或 Skills 改进。</p>' : ''}<details><summary>统计口径与限制</summary><p class="audit-note">${esc(data.notice)}</p><p class="audit-note">${data.truncated ? '当前仅分析最近2000次执行，结果已截断。' : ''}人工评审不改变自动出口统计；不能用这些数字直接进行个人绩效排名。</p></details></section>
      <section><div class="audit-toolbar"><h3>优先改进点</h3><small>只读建议 · 未修改流程或 Skills</small></div><div class="audit-improvements">${proposals.map((v, i) => `<article><strong>${esc(v.title)}</strong><span>${v.count} 次执行</span><small class="audit-category">${v.category === 'evidence' ? '先补齐采集证据' : '验证质量观察'}</small><p>${esc(v.suggestion)}</p><div>${v.run_ids.map(id => `<button class="secondary" data-run="${id}">#${id}</button>`).join('')}<button data-proposal="${i}" class="secondary">查看改进方案</button></div></article>`).join('') || '<p class="audit-empty">暂无可提取的改进点</p>'}</div></section>`;
  }
  function runTable(data) {
    return `<form class="audit-search" data-form="search"><input name="q" placeholder="任务、编号或成员" aria-label="搜索任务" value="${esc(keyword)}"><button class="secondary">查询</button></form>
      <div class="audit-table-wrap"><table><thead><tr>${['任务 / 成员', '任务类型 / 阶段', '当前候选', '实际验证', '出口结果', '阻塞 / 下一步'].map(v => `<th>${v}</th>`).join('')}</tr></thead><tbody>${data.runs.map(r => `<tr><td><button class="audit-open" data-run="${r.id}">${esc(r.title)}</button><small>#${r.id} · ${esc(r.task_id)} · ${esc(r.member_name)}</small>${r.cpd_result ? `<small>CPD · ${esc(cpdOutcomes[r.cpd_result.outcome])} · ${r.cpd_result.attempts} 次尝试</small>` : ''}</td><td>${esc(types[r.state.task_type || r.policy.task_type] || '软件开发')}<small>${esc(stages[r.stage] || r.stage)}</small></td><td><code>${esc(r.state.candidate_id?.slice(0, 10) || '未采集')}</code></td><td>${(r.policy.required_checks || ['build', 'deploy', 'test']).map(k => { const c = r.state.checks?.[k]; return `<span class="audit-proof">${kinds[k]} ${!c ? '未采集' : c.candidate_id !== r.state.candidate_id ? '旧版本' : c.exit_code === 0 ? '命令成功' : '失败'}</span>`; }).join('')}</td><td>${badge(r)}${r.review ? `<small>${esc(statuses[r.status])}</small>` : ''}</td><td>${esc(r.state.blocker || '无已上报阻塞')}<small>${esc(r.state.next_step || '')}</small></td></tr>`).join('') || '<tr><td colspan="6" class="audit-empty">暂无执行记录。点击“接入插件”导入配置后开始试用。</td></tr>'}</tbody></table></div>
      <footer class="audit-pagination"><span>共 ${data.total} 次执行 · 第 ${data.page} 页</span><div><button data-audit="prev" class="secondary" ${page <= 1 ? 'disabled' : ''}>上一页</button><button data-audit="next" class="secondary" ${page * 30 >= data.total ? 'disabled' : ''}>下一页</button></div></footer>`;
  }
  function abForm() {
    const experiment = experiments.find(v => v.evaluation_id === selectedExperiment) || experiments[0];
    selectedExperiment = experiment?.evaluation_id || '';
    const variants = experiment?.variants || [];
    return `<h3>A/B 对照</h3><form data-form="ab" class="audit-ab-form"><label>已采集评测<select name="evaluation_id" required>${experiments.map(v => `<option value="${esc(v.evaluation_id)}" ${v.evaluation_id === selectedExperiment ? 'selected' : ''}>${esc(v.evaluation_id)} · ${v.runs} 次执行</option>`).join('')}</select></label>${['left', 'right'].map((side, i) => `<label>${i === 0 ? '原方案' : '候选方案'}<select name="${side}" required>${variants.map((v, n) => `<option value="${esc(v.name)}" ${n === i ? 'selected' : ''}>${esc(v.name)} · ${v.runs} 次</option>`).join('')}</select></label>`).join('')}<button ${variants.length < 2 ? 'disabled' : ''}>对照结果</button></form>${!experiment ? '<p class="audit-empty">暂无评测记录。改进方案中可下载 A/B 计划，执行后自动出现在这里。</p>' : variants.length < 2 ? '<p class="audit-warning">当前只有一个方案，等待另一组执行数据。</p>' : ''}<div id="audit-ab-result"></div>`;
  }
  function proposalDetail(index) {
    const p = proposals[index];
    dialog(p.title, `<span class="audit-badge">只读草案</span><p>关联 ${p.count} 次执行：${p.run_ids.map(id => `<button data-run="${id}" class="secondary">#${id}</button>`).join('')}</p><h3>建议流程</h3><ol>${p.flow.map(v => `<li>${esc(v)}</li>`).join('')}</ol><h3>Skills 补充建议</h3><p>${esc(p.skill_suggestion)}</p><h3>A/B 验证计划</h3><p>原方案 A 与候选方案 B 每题等量重复，固定基线、模型、环境与出口规则。优先只改一个因素，并保留失败、缺证和退化样本。</p>${p.missing_controls.length ? `<p class="audit-warning">仍需补充：${esc(p.missing_controls.join('、'))}</p>` : ''}<p class="audit-note">建议尚未证明根因。导出文件不会自动安装或执行；采用与否由负责人决定。</p><div class="audit-actions"><button data-draft="${index}" class="secondary">导出建议</button><button data-plan="${index}" class="secondary">下载 A/B 计划</button><button data-go-ab="true">查看已有对照</button></div>`);
  }
  function health(data) {
    return `<h3>采集状态</h3><p class="audit-note">心跳约每分钟上报。离线时服务器不知道最新积压数，DSH 可调用 audit_status；CPD 请查看采集器输出和本地队列。数量为客户端声明。CPD 心跳表示采集器在线，不代表平台或 Agent 进程在线。</p><div class="audit-table-wrap"><table><thead><tr><th>客户端 / 成员</th><th>连接状态</th><th>最近心跳 / IP</th><th>待上传</th><th>版本 / 最近错误</th></tr></thead><tbody>${data.clients.map(c => { const online = c.last_seen && Date.now() - new Date(c.last_seen).getTime() < 180000; return `<tr><td>${esc(c.label)}<small>${esc(c.display_name)}</small></td><td>${c.revoked_at ? '已撤销' : new Date(c.expires_at) < new Date() ? '已过期' : online ? '近期在线' : '离线或未接入'}</td><td>${esc(c.last_seen || '尚未连接')}<small>${esc(c.last_ip || 'IP 未记录')} · ${c.ip_source === 'trusted_proxy' ? '可信代理转发' : '直连来源'}</small></td><td>${c.health.pending ?? '未知'}</td><td>${esc(c.health.version || '未采集')}<small>${esc(c.health.last_error || '无已上报错误')}</small></td></tr>`; }).join('') || '<tr><td colspan="5" class="audit-empty">尚无客户端</td></tr>'}</tbody></table></div>`;
  }
  async function load() {
    const captured = context();
    if (scope !== captured) { tab = 'overview'; page = 1; keyword = ''; taskType = ''; current = null; selectedExperiment = ''; }
    scope = captured; const ticket = ++generation; root.querySelector('dialog')?.close();
    const path = tab === 'overview' ? `insights?days=${days}&task_type=${encodeURIComponent(taskType)}` : tab === 'health' ? 'health' : tab === 'runs' ? `runs?page=${page}&q=${encodeURIComponent(keyword)}` : 'experiments';
    const data = path ? await api('/api/ai-audit/' + path) : null;
    if (ticket !== generation || captured !== context()) return;
    if (tab === 'ab') experiments = data.experiments;
    root.innerHTML = toolbar() + (tab === 'overview' ? overview(data) : tab === 'runs' ? runTable(data) : tab === 'health' ? health(data) : abForm());
  }
  async function detail(id, before = '') {
    const captured = context(), ticket = generation;
    const data = await api(`/api/ai-audit/runs/${id}${before ? `?before=${before}` : ''}`);
    if (captured !== context() || ticket !== generation) return;
    current = data.run; const r = current, s = r.state;
    dialog(r.title, `${badge(r)}<p>${esc(r.member_name)} · ${esc(r.task_id)}</p>${cpdDetail(r)}<h3>出口证据</h3><code class="audit-hash">${esc(s.candidate_id || '未采集完整快照')}</code><ul class="audit-gaps">${r.gate_reasons.map(v => `<li>${esc(v)}</li>`).join('') || '<li>当前候选已满足出口规则，自动标记通过。客户端证据仍需结合实际业务判断。</li>'}</ul><p>模板版本 ${r.policy.template_version ?? '独立配置'} · 测试集 ${esc(r.policy.suite_version || '未配置')} · 必跑用例 ${esc(r.policy.case_ids?.join('、') || '未配置')}</p>
      ${r.review ? `<p>历史人工意见：${esc(statuses[r.status] || r.status)} · ${esc(r.review.note)}</p>` : ''}
      <h3>实际验证报告</h3>${Object.entries(s.checks || {}).map(([k, c]) => `<details><summary>${kinds[k]} · ${esc(c.result || '未确定')}</summary><pre>${esc(JSON.stringify(c, null, 2))}</pre></details>`).join('') || '<p>暂无验证报告</p>'}
      <h3>事件时间线</h3><div class="audit-events">${data.events.map(e => `<article><strong>${esc(e.type)}</strong><small>${esc(e.time)} · #${e.local_sequence} · ${esc(e.evidence)} · IP ${esc(e.source_ip || '未记录')}</small><details><summary>事件摘要</summary><pre>${esc(JSON.stringify(e.data, null, 2))}</pre></details></article>`).join('')}</div>${data.next_before ? `<button data-before="${data.next_before}" data-run-page="${r.id}" class="secondary">更早的事件</button>` : ''}`);
  }
  async function clients() {
    const captured = context(), ticket = generation;
    const data = await api('/api/ai-audit/clients');
    if (captured !== context() || ticket !== generation) return;
    dialog('接入只读采集插件', `<p>CPD：解压接入包，在能读取平台结果的电脑选择平台目录，然后启动采集器；Linux 使用包内 Python 脚本，无需 DSH 或 Node。身份为运行采集器的系统工号账号。</p><details><summary>DSH 接入步骤</summary><ol><li>下载接入包，在 DSH 插件管理器导入包中的 tgz。</li><li>双击 setup/auto-connect.cmd，选择允许采集的工程。</li><li>重启 DSH，使用 audit_status 查看连接状态。</li></ol></details><p>无需新增环境变量或手填 Token。系统成员工号须与当前电脑账号匹配。</p>
      <form data-form="package"><label>结果来源<select name="collector"><option value="cpd-local">CPD 本地结果</option value="dsh">DSH 执行事件</option></select></label><label>采集服务<input name="endpoint" required type="url" maxlength="500" value="${esc(location.origin + '/api/ai-audit')}"></label><label>DSH 默认任务类型<select name="task_type">${Object.entries(types).map(([k,v]) => `<option value="${k}">${v}</option>`).join('')}</select></label><details><summary>证书选项</summary><label class="audit-check"><input type="checkbox" name="skip_tls">仅对采集请求跳过自签名证书校验（风险选项）</label></details><button>下载采集器与接入配置</button></form>
      <p class="audit-note">本机地址仅用于本机试用；其他电脑请使用内网 HTTPS 地址。只采集执行元数据和文件哈希，不修改代码、流程或 Skills，不自动运行测试。验证结论需要现有工具产生的逐用例报告。</p>
      <details><summary>已关联设备（${data.clients.length}）</summary><div class="audit-clients">${data.clients.map(c => `<article><strong>${esc(c.label)}</strong><small>工号 ${esc(c.os_username)} · 最近 IP ${esc(c.last_ip || '暂无')} · 有效期 ${esc(c.expires_at)}</small>${c.revoked_at ? '已撤销' : `<button class="secondary" data-revoke="${c.id}">撤销</button>`}</article>`).join('')}</div></details>`);
  }
  async function templateList() {
    const captured = context(), data = await api('/api/ai-audit/templates'); if (captured !== context()) return;
    templates = data.templates;
    dialog('团队出口模板 · 配置一次，用于后续执行', `<p>历史执行保留原模板，防止改变趋势统计口径。验证必须提供逐用例报告；无需逐任务审核。</p>${templates.map(p => `<article><h3>${types[p.task_type]} · v${p.template_version}</h3><p>${esc(p.suite_version || '尚未配置测试集')} · ${esc(p.case_ids.join('、') || '尚未配置必跑用例')}</p><button class="secondary" data-template="${p.task_type}">配置</button></article>`).join('')}`);
  }
  function templateForm(kind) {
    const p = templates.find(v => v.task_type === kind);
    dialog('配置 ' + types[kind] + ' 出口', `<form data-form="template"><input type="hidden" name="task_type" value="${kind}"><input type="hidden" name="version" value="${p.template_version}">${field('测试集版本', 'suite_version', p.suite_version)}${field('必跑用例编号，每行一个', 'case_ids', p.case_ids.join('\n'), true)}${Object.entries(kinds).map(([k, v]) => `<label class="audit-check"><input type="checkbox" name="check_${k}" ${p.required_checks.includes(k) ? 'checked' : ''} ${k === 'test' ? 'disabled checked' : ''}>必须完成${v}</label>`).join('')}<button>保存新版本</button></form>`);
  }
  root.addEventListener('click', async e => {
    const b = e.target.closest('button'); if (!b || b.disabled) return;
    if (b.dataset.audit === 'close') return root.querySelector('dialog')?.close();
    b.disabled = true;
    try {
      if (b.dataset.run) return await detail(b.dataset.run);
      if (b.dataset.before) return await detail(b.dataset.runPage, b.dataset.before);
      if (b.dataset.tab) { tab = b.dataset.tab; return await load(); }
      if (b.dataset.draft !== undefined) return download('improvement-proposal.md', proposals[Number(b.dataset.draft)].draft);
      if (b.dataset.proposal !== undefined) return proposalDetail(Number(b.dataset.proposal));
      if (b.dataset.plan !== undefined) return download('ab-observation-plan.json', JSON.stringify(proposals[Number(b.dataset.plan)].ab_plan, null, 2), 'application/json');
      if (b.dataset.goAb) { tab = 'ab'; return await load(); }
      if (b.dataset.template) return templateForm(b.dataset.template);
      if (b.dataset.revoke) { dialog('撤销接入', `<p>停止该客户端上报，保留历史数据。</p><button data-confirm-revoke="${b.dataset.revoke}">确认撤销</button>`); return; }
      if (b.dataset.confirmRevoke) { await api(`/api/ai-audit/clients/${b.dataset.confirmRevoke}`, { method: 'DELETE' }); return await clients(); }
      const a = b.dataset.audit;
      if (a === 'clients') return await clients();
      if (a === 'templates') return await templateList();
      if (a === 'prev') page--; if (a === 'next') page++;
      if (['prev', 'next', 'refresh'].includes(a)) await load();
    } catch (error) { if (error.name !== 'AbortError') toast(error.message); } finally { b.disabled = false; }
  });
  root.addEventListener('change', e => {
    if (e.target.matches('form[data-form="ab"] select[name="evaluation_id"]')) {
      selectedExperiment = e.target.value;
      root.innerHTML = toolbar() + abForm();
    }
  });
  root.addEventListener('submit', async e => {
    const form = e.target.closest('form[data-form]'); if (!form) return; e.preventDefault();
    const data = Object.fromEntries(new FormData(form)), b = form.querySelector('button'), captured = context(), ticket = generation; b.disabled = true;
    try {
      if (form.dataset.form === 'filters') { days = Number(data.days); taskType = data.task_type; return await load(); }
      if (form.dataset.form === 'search') { keyword = data.q; page = 1; return await load(); }
      if (form.dataset.form === 'package') {
        const packageRoute = data.collector === 'cpd-local' ? 'cpd-package' : 'package';
        const r = await api(`/api/ai-audit/${packageRoute}?${new URLSearchParams({ endpoint: data.endpoint, task_type: data.task_type, verify_tls: String(data.skip_tls !== 'on') })}`);
        if (captured !== context() || ticket !== generation || !form.isConnected) return;
        download(r.filename, Uint8Array.from(atob(r.archive_base64), c => c.charCodeAt(0)), 'application/zip');
        toast('已下载插件与接入配置，不含个人凭证'); return;
      }
      if (form.dataset.form === 'template') {
        await send('templates', 'POST', { task_type: data.task_type, version: Number(data.version), suite_version: data.suite_version, case_ids: data.case_ids.split(/\r?\n/).map(v => v.trim()).filter(Boolean), required_checks: ['test', ...['build', 'deploy'].filter(k => data['check_' + k] === 'on')] });
        if (captured !== context()) return; toast('已保存；后续执行使用新模板'); return await templateList();
      }
      if (form.dataset.form === 'ab') {
        const r = await api(`/api/ai-audit/ab?evaluation_id=${encodeURIComponent(data.evaluation_id)}&left=${encodeURIComponent(data.left)}&right=${encodeURIComponent(data.right)}`); if (captured !== context() || tab !== 'ab' || ticket !== generation || !form.isConnected) return;
        root.querySelector('#audit-ab-result').innerHTML = `<div class="audit-toolbar"><h3>${esc(r.left_variant)} → ${esc(r.right_variant)}</h3><span class="audit-direction ${r.direction}">${directionText(r)}</span></div><p>${esc(r.conclusion)}</p>${r.regressions.length ? `<p class="audit-warning">发现退化用例：${esc(r.regressions.join('、'))}。整体上升也不能掩盖单项退化。</p>` : ''}<div class="audit-table-wrap"><table><thead><tr><th>指标</th><th>A · ${esc(r.left_variant)}</th><th>B · ${esc(r.right_variant)}</th></tr></thead><tbody>${[['配对执行', 'runs'], ['有效验证', 'evaluated'], ['证据覆盖率', 'coverage_rate'], ['出口通过率', 'pass_rate'], ['首次通过率', 'first_pass_rate'], ['达出口历时中位数', 'median_exit_ms'], ['累计命令耗时中位数', 'median_validation_ms'], ['返修次数中位数', 'median_retries']].map(([label, k]) => `<tr><th>${label}</th>${['left', 'right'].map(side => `<td>${k.includes('rate') ? rate(r[side][k]) : k.endsWith('_ms') ? duration(r[side][k]) : r[side][k] ?? '—'}</td>`).join('')}</tr>`).join('')}</tbody></table></div><h3>逐题对照</h3>${r.cases.map(c => `<p>${esc(c.case_id)} · ${c.pairs} 对 · A ${rate(c.left.pass_rate)} → B ${rate(c.right.pass_rate)} · ${[...c.run_ids.left, ...c.run_ids.right].map(id => `<button class="secondary" data-run="${id}">#${id}</button>`).join('')}</p>`).join('') || '<p>暂无同条件配对。</p>'}<details><summary>排除的执行（${r.excluded.length}）</summary>${r.excluded.map(v => `<p>#${v.id} · ${esc(v.reason)}</p>`).join('')}</details><p class="audit-note">${r.truncated ? '最近2000次执行之外的数据未纳入。' : ''}采用同条件等量配对，不自动运行或发布 Skills。混合版本、缺失条件不作提升结论。</p>`; return;
      }
    } catch (error) { if (error.name !== 'AbortError') toast(error.message); } finally { b.disabled = false; }
  });
  const observer = new MutationObserver(() => {
    if (!root.classList.contains('active') || document.getElementById('appView').classList.contains('hidden')) { root.querySelector('dialog')?.close(); current = null; generation++; }
  });
  observer.observe(root, { attributes: true, attributeFilter: ['class'] }); observer.observe(document.getElementById('appView'), { attributes: true, attributeFilter: ['class'] });
  return { load };
}
