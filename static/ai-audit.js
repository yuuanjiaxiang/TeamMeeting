const statuses = { pending: '待补证据', ready: '待人工评审', accepted: '已验收', rejected: '需返修', stale: '验收已失效' };
const stages = { analysis: '分析', development: '开发', build: '编译', deploy: '部署', validation: '验证', review: '评审', blocked: '阻塞', done: '完成（自述）' };
const kinds = { build: '编译', deploy: '部署', test: '测试' };
const evidence = { observed: '客户端观测', tool: '工具报告', self_report: 'AI 自述' };

export function createAiAudit({ api, state, escapeHtml: esc, toast, canOperate }) {
  const root = document.getElementById('ai-audit');
  let page = 1, keyword = '', status = '', tab = 'runs', scope = '', current = null, generation = 0, rows = [];
  const context = () => `${state.user?.id}|${state.organization?.selected?.id}`;
  const badge = (s) => `<span class="audit-badge ${esc(s)}">${esc(statuses[s] || s)}</span>`;
  const send = (path, method, data) => api(`/api/ai-audit/${path}`, { method, body: JSON.stringify(data) });
  const field = (label, name, value = '', area = false) => `<label>${label}${area ? `<textarea name="${name}" required maxlength="2000">${esc(value)}</textarea>` : `<input name="${name}" required maxlength="200" value="${esc(value)}">`}</label>`;

  function dialog(title, content) {
    root.querySelector('dialog')?.remove();
    const el = document.createElement('dialog');
    el.className = 'audit-dialog';
    el.innerHTML = `<header><h2>${esc(title)}</h2><button type="button" class="secondary" data-audit="close" aria-label="关闭" title="关闭">×</button></header><div class="audit-dialog-body">${content}</div>`;
    root.append(el);
    el.addEventListener('close', () => { el.remove(); });
    el.showModal();
    return el;
  }

  async function load() {
    const nextScope = context();
    if (scope !== nextScope) { page = 1; keyword = ''; status = ''; tab = 'runs'; current = null; }
    scope = nextScope;
    const ticket = ++generation;
    root.querySelector('dialog')?.close();
    const data = await api(`/api/ai-audit/runs?page=${page}&q=${encodeURIComponent(keyword)}&status=${encodeURIComponent(status)}`);
    if (ticket !== generation || nextScope !== context()) return;
    rows = data.runs;
    root.innerHTML = `<div class="audit-toolbar"><div class="audit-tabs" role="tablist"><button data-audit="runs" class="${tab === 'runs' ? 'active' : ''}" role="tab" aria-selected="${tab === 'runs'}">任务与迭代</button><button data-audit="evaluations" class="${tab === 'evaluations' ? 'active' : ''}" role="tab" aria-selected="${tab === 'evaluations'}">规则 / Skills 对照</button></div><div><button data-audit="clients" class="secondary">采集接入</button><button data-audit="refresh" class="secondary" title="刷新" aria-label="刷新">↻</button></div></div>
      <div class="audit-metrics">${Object.entries(statuses).map(([key, label]) => `<button data-status="${key}" class="audit-metric"><small>${label}</small><strong>${data.counts[key] || 0}</strong></button>`).join('')}</div>
      <form class="audit-search" data-form="search"><input name="q" aria-label="搜索任务或成员" placeholder="任务、编号或成员" value="${esc(keyword)}"><select name="status" aria-label="验收状态"><option value="">全部状态</option>${Object.entries(statuses).map(([k, v]) => `<option value="${k}" ${status === k ? 'selected' : ''}>${v}</option>`).join('')}</select><button type="submit" class="secondary">查询</button></form>
      ${tab === 'evaluations' ? '<button data-audit="compare" class="secondary">选择两次执行对照</button>' : ''}
      <div class="audit-table-wrap"><table><thead><tr>${(tab === 'runs' ? ['任务 / 成员', '开发阶段', '候选版本', '当前证据', '验收状态', '阻塞 / 下一步'] : ['评测 / 问题', '对照版本', '规则 / Skills', '测试集', '验收状态', '成员']).map(v => `<th>${v}</th>`).join('')}</tr></thead><tbody>${data.runs.map(r => row(r)).join('') || '<tr><td colspan="6" class="audit-empty">暂无任务记录</td></tr>'}</tbody></table></div>
      <footer class="audit-pagination"><span>共 ${data.total} 次执行 · 第 ${data.page} 页</span><div><button data-audit="prev" class="secondary" ${page <= 1 ? 'disabled' : ''}>上一页</button><button data-audit="next" class="secondary" ${page * 30 >= data.total ? 'disabled' : ''}>下一页</button></div></footer>`;
  }

  function row(r) {
    const s = r.state;
    const open = `<button class="audit-open" data-run="${r.id}">${esc(r.title)}</button><small>#${r.id} · ${esc(r.task_id)} · ${esc(r.member_name)}</small>`;
    const proof = Object.keys(kinds).map(k => { const c = s.checks?.[k]; return `<span class="audit-proof ${c && c.candidate_id === s.candidate_id && c.unchanged === true && c.exit_code === 0 ? 'observed' : ''}">${kinds[k]} ${!c ? '未采集' : c.candidate_id !== s.candidate_id ? '旧版本' : c.exit_code === 0 ? '已上报' : '失败'}</span>`; }).join('');
    return tab === 'runs' ? `<tr><td>${open}</td><td>${esc(stages[r.stage] || r.stage)}</td><td><code title="${esc(s.candidate_id || '')}">${esc(s.candidate_id?.slice(0, 10) || '未采集')}</code></td><td>${proof}</td><td>${badge(r.status)}</td><td>${esc(s.blocker || '无已上报阻塞')}<small>${esc(s.next_step || '未填写下一步')}</small></td></tr>` : `<tr><td>${open}<small>${esc(s.evaluation_id || '未关联评测')} / ${esc(s.case_id || '未关联问题')}</small></td><td>${esc(s.variant || '未指定')}</td><td>${esc(s.rules_version || '未采集')}<small>${esc(s.skills_version || '未采集')}</small></td><td>${esc(s.checks?.test?.report?.suite_version || '未采集')}</td><td>${badge(r.status)}</td><td>${esc(r.member_name)}</td></tr>`;
  }

  async function detail(id, before = '') {
    const captured = context();
    const data = await api(`/api/ai-audit/runs/${id}${before ? `?before=${before}` : ''}`);
    if (captured !== context()) return;
    current = data.run;
    const r = current, s = r.state;
    dialog(r.title, `<div class="audit-detail-meta">${badge(r.status)}<span>${esc(r.member_name)} · ${esc(r.task_id)}</span></div>
      <ol class="audit-loop">${['analysis', 'development', 'build', 'deploy', 'validation', 'review'].map(k => `<li class="${r.stage === k ? 'current' : ''}">${stages[k]}</li>`).join('')}</ol>
      <h3>候选版本与出口</h3><code class="audit-hash">${esc(s.candidate_id || '未采集完整快照')}</code>
      <ul class="audit-gaps">${r.gate_reasons.map(v => `<li>${esc(v)}</li>`).join('') || '<li>工具证据已齐备，仍需人工核对独立验收来源与运行环境。</li>'}</ul>
      <dl><dt>修改范围</dt><dd>${esc(r.policy.scope || '待管理员确认')}</dd><dt>基线 / 目标断言</dt><dd>${esc(r.policy.baseline || '待管理员确认')}</dd><dt>必跑用例</dt><dd>${esc(r.policy.case_ids?.join('、') || '未配置')}</dd><dt>测试集版本</dt><dd>${esc(r.policy.suite_version || '未配置')}</dd></dl>
      ${r.review ? `<section class="audit-review"><h3>最近人工评审</h3><p>${esc(r.review.reviewer)} · ${esc(r.review.time)} · ${esc(statuses[r.review.outcome])}</p><p>${esc(r.review.note)}</p></section>` : ''}
      ${state.user?.role === 'admin' ? '<div class="audit-actions"><button data-audit="policy" class="secondary">确认出口规则</button><button data-audit="review">人工评审</button></div>' : ''}
      <h3>执行证据</h3>${Object.entries(s.checks || {}).map(([k, c]) => `<details><summary>${kinds[k]} · ${esc(c.result || '未确定')} · ${c.candidate_id === s.candidate_id ? '当前候选' : '旧候选'}</summary><pre>${esc(JSON.stringify(c, null, 2))}</pre></details>`).join('') || '<p>暂无工具报告</p>'}
      <h3>事件时间线</h3><div class="audit-events">${data.events.map(e => `<article><div><strong>${esc(e.type)}</strong><span>${esc(evidence[e.evidence])}</span></div><small>${esc(e.time)} · #${e.local_sequence}</small><details><summary>事件摘要</summary><pre>${esc(JSON.stringify(e.data, null, 2))}</pre></details></article>`).join('')}</div>${data.next_before ? `<button class="secondary" data-before="${data.next_before}" data-run-page="${r.id}">更早的事件</button>` : ''}`);
  }

  async function clients() {
    const captured = context();
    const data = await api('/api/ai-audit/clients');
    if (captured !== context()) return;
    dialog('采集接入', `<p>凭证仅用于本人所属团队的事件上报，90 天有效。每个客户端缓存目录使用独立凭证。</p>${canOperate('ai-audit', 'create') ? `<form data-form="client">${field('客户端名称', 'label')}<button>创建凭证</button></form>` : ''}<div class="audit-clients">${data.clients.map(c => `<article><strong>${esc(c.label)}</strong><small>有效期 ${esc(c.expires_at)} · 最近上报 ${esc(c.last_seen || '暂无')}</small>${c.revoked_at ? '<span>已撤销</span>' : `<button class="secondary" data-revoke="${c.id}">撤销</button>`}</article>`).join('')}</div>`);
  }

  async function action(e) {
    const b = e.target.closest('button');
    if (!b || b.disabled) return;
    if (b.dataset.audit === 'close') { root.querySelector('dialog')?.close(); return; }
    b.disabled = true;
    try {
      if (b.dataset.run) return await detail(b.dataset.run);
      if (b.dataset.before) return await detail(b.dataset.runPage, b.dataset.before);
      if (b.dataset.status) { status = b.dataset.status; page = 1; return await load(); }
      if (b.dataset.revoke) {
        dialog('撤销采集凭证', `<p>此客户端将停止上报；已收集证据仍会保留。</p><button data-confirm-revoke="${b.dataset.revoke}">确认撤销</button>`);
        return;
      }
      if (b.dataset.confirmRevoke) { await api(`/api/ai-audit/clients/${b.dataset.confirmRevoke}`, { method: 'DELETE' }); return await clients(); }
      const a = b.dataset.audit;
      if (a === 'compare') {
        dialog('规则 / Skills 执行对照', `<form data-form="compare">${['left', 'right'].map((key, i) => `<label>${i ? '新版执行编号' : '旧版执行编号'}<input name="${key}" type="number" min="1" required list="audit-run-ids"></label>`).join('')}<datalist id="audit-run-ids">${rows.map(r => `<option value="${r.id}">${esc(r.title)} · ${esc(r.state.variant || r.run_id)}</option>`).join('')}</datalist><button>对照</button></form>`);
        return;
      }
      if (a === 'clients') return await clients();
      if (a === 'policy') {
        const p = current.policy;
        dialog('确认出口规则', `<form data-form="policy">${field('独立测试集版本', 'suite_version', p.suite_version)}${field('必跑用例编号（每行一个）', 'case_ids', p.case_ids?.join('\n'), true)}${field('允许修改范围 / 禁改项', 'scope', p.scope, true)}${field('基线复现证据 / 目标断言', 'baseline', p.baseline, true)}<button>确认规则并使旧评审失效</button></form>`);
        return;
      }
      if (a === 'review') {
        dialog('人工评审', `<form data-form="review"><label>结论<select name="outcome"><option value="rejected">退回修改</option><option value="accepted" ${current.gate_reasons.length ? 'disabled' : ''}>验收通过</option></select></label><label class="audit-check"><input type="checkbox" name="scope_confirmed">已核对修改范围、独立验收来源及逐用例证据</label><label class="audit-check"><input type="checkbox" name="environment_confirmed">已核对实际部署版本与环境配置</label>${field('评审依据 / 退回原因', 'note', '', true)}<button>保存评审</button></form>`);
        return;
      }
      if (a === 'prev') page--;
      if (a === 'next') page++;
      if (a === 'runs' || a === 'evaluations') tab = a;
      if (['prev', 'next', 'runs', 'evaluations', 'refresh'].includes(a)) await load();
    } catch (error) { if (error.name !== 'AbortError') toast(error.message); }
    finally { b.disabled = false; }
  }

  root.addEventListener('click', action);
  root.addEventListener('submit', async e => {
    const form = e.target.closest('form[data-form]');
    if (!form) return;
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    const button = form.querySelector('button');
    button.disabled = true;
    const captured = context();
    try {
      if (form.dataset.form === 'search') { keyword = data.q; status = data.status; page = 1; return await load(); }
      if (form.dataset.form === 'compare') {
        const result = await api(`/api/ai-audit/compare?left=${encodeURIComponent(data.left)}&right=${encodeURIComponent(data.right)}`);
        if (captured !== context()) return;
        const labels = { variant: '对照版本', rules_version: '规则版本', skills_version: 'Skills 版本', evaluation_id: '评测集', case_id: '问题编号', baseline_commit: '代码基线', environment_id: '环境', model_version: '模型版本', dataset_split: '数据分组', suite_version: '测试集版本', case_ids: '必跑用例', same_run: '选择了同一次执行' };
        dialog('执行对照结果', `<p>${esc(result.conclusion)}</p>${result.mismatches.length ? `<ul class="audit-gaps">${result.mismatches.map(k => `<li>${labels[k]}：缺失或不一致</li>`).join('')}</ul>` : ''}<table><thead><tr><th>维度</th><th>旧版</th><th>新版</th></tr></thead><tbody>${['variant','rules_version','skills_version', 'baseline_commit','environment_id','model_version','dataset_split'].map(k => `<tr><th>${esc(labels[k] || k)}</th><td>${esc(result.left.state[k] || '未采集')}</td><td>${esc(result.right.state[k] || '未采集')}</td></tr>`).join('')}<tr><th>人工验收</th><td>${badge(result.left.status)}</td><td>${badge(result.right.status)}</td></tr></tbody></table>`);
        return;
      }
      if (form.dataset.form === 'client') {
        const c = await send('clients', 'POST', data);
        if (captured !== context()) return;
        dialog('凭证仅展示一次', `<p>请妥善保存，不要提交到 Git。插件安装与命令包装说明见工程 docs/AI_AUDIT.md。</p><pre>${esc(`$env:DSH_AUDIT_ENDPOINT = "${location.origin}${c.endpoint_path}"\n$env:DSH_AUDIT_TOKEN = "${c.token}"\n$env:DSH_AUDIT_MEMBER = "${c.member_id}"`)}</pre><p>有效期：${esc(c.expires_at)}</p>`);
        return;
      }
      const id = current.id;
      const payload = { ...data, revision: current.revision, candidate_id: current.state.candidate_id };
      if (form.dataset.form === 'policy') payload.case_ids = data.case_ids.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
      else { payload.scope_confirmed = data.scope_confirmed === 'on'; payload.environment_confirmed = data.environment_confirmed === 'on'; }
      await send(`runs/${id}/${form.dataset.form}`, form.dataset.form === 'policy' ? 'PATCH' : 'POST', payload);
      if (captured !== context()) return;
      await load(); await detail(id); toast('已保存');
    } catch (error) { if (error.name !== 'AbortError') toast(error.message); }
    finally { button.disabled = false; }
  });
  // Close top-layer dialogs immediately when navigation/auth changes hide this module.
  const observer = new MutationObserver(() => {
    if (!root.classList.contains('active') || document.getElementById('appView').classList.contains('hidden')) {
      root.querySelector('dialog')?.close(); current = null; generation++;
    }
  });
  observer.observe(root, { attributes: true, attributeFilter: ['class'] });
  observer.observe(document.getElementById('appView'), { attributes: true, attributeFilter: ['class'] });
  return { load };
}
