const labels = {
  failed: "失败", question: "待澄清", pending_images: "待补图", review: "待确认",
  ready: "待启动", stale: "待核实", unverified: "证据不全",
};
const count = value => (value ?? 0).toLocaleString("zh-CN");
const percent = (a, b) => b ? (100 * (a || 0) / b).toFixed(1) + "%" : "—";
const elapsed = seconds => seconds < 60 ? Math.round(seconds) + " 秒"
  : seconds < 3600 ? (seconds / 60).toFixed(1) + " 分钟" : (seconds / 3600).toFixed(1) + " 小时";
const stamp = value => value ? new Date(value * 1000).toLocaleString("zh-CN", {
  timeZone: "Asia/Shanghai", hour12: false,
}) : "暂无上报";

export function reportHtml(data, esc) {
  const { totals: t, stages, teams, signals, issues } = data;
  const names = Object.fromEntries(stages.map(row => [row.key, row.name]));
  const main = stages.slice(0, 3);
  const sum = field => main.reduce((acc, s) => acc + (s[field] || 0), 0);
  const metrics = [
    ["启动工作流", count(t.runs), count(teams.length) + " 个团队有数据"],
    ["可交付", count(t.done), "占全部启动 " + percent(t.done, t.runs)],
    ["当前失败", count(t.failed), count(t.recovered) + " 条失败后已恢复"],
    ["等待推进", count(t.waiting), "另有 " + count(t.running) + " 条执行中"],
    ["已记录 Token", sum("known") ? count(sum("tokens")) : "—", "记录覆盖 " + count(sum("known")) + " / " + count(sum("attempts")) + " 次尝试"],
  ];
  const cards = '<div class="cpd-metrics">' + metrics.map(([title, value, hint]) =>
    '<article><span>' + title + '</span><strong>' + value + '</strong><small>' + hint + '</small></article>').join("") + '</div>';
  if (!t.runs) return cards + '<section class="panel"><h2>所选范围暂无运行</h2><p>检查团队与开始日期，或请管理员确认部署机已接入并完成首次同步。</p></section>';
  const table = (columns, rows) => '<div class="cpd-scroll"><table><thead><tr>' +
    columns.map(c => '<th scope="col">' + c + '</th>').join("") + '</tr></thead><tbody>' +
    rows.map(row => '<tr>' + row.map(cell => '<td>' + cell + '</td>').join("") + '</tr>').join("") +
    '</tbody></table></div>';
  const stagesTable = table(["阶段", "尝试", "成功", "失败", "失败率", "计时样本", "平均用时", "累计用时"], stages.map(s => [
    (main.includes(s) ? "" : "↳ ") + esc(s.name), count(s.attempts), count(s.done), count(s.failed),
    s.fail_pct == null ? "—" : '<span class="cpd-rate"><i style="width:' + Number(s.fail_pct) + '%"></i>' + s.fail_pct + '%</span>',
    count(s.samples), s.samples ? elapsed(s.avg_ms / 1000) : "—", s.samples ? elapsed(s.ms / 1000) : "—",
  ]));
  const observations = signals.map((s, i) =>
    '<article><b>' + (i + 1) + ' · ' + esc(s.title) + '</b><small>' + esc(s.evidence) + '</small><p>' + esc(s.advice) + '</p></article>'
  ).join("") || "<p>当前没有已识别的卡点。各子阶段至少有 3 条计时样本后才参与耗时对比。</p>";
  const breakdown = table(["团队", "启动", "可交付", "可交付占比", "失败", "等待", "执行中", "证据不全"], teams.map(g => [
    esc(g.name), count(g.runs), count(g.done), percent(g.done, g.runs), count(g.failed), count(g.waiting), count(g.running), count(g.unverified),
  ]));
  const detail = issues.length ? '<section class="panel"><h2>待跟进运行 · ' + data.issue_count + '</h2>' +
    table(["团队", "上报源", "环境 / 运行标识", "阶段", "状态", "距上次变更"], issues.map(r => [
      esc(r.team), esc(r.source), esc(r.profile) + " / " + esc(r.run), esc(names[r.stage]), esc(labels[r.status]), elapsed(r.age),
    ])) + '<p>最多列出 50 条，优先显示当前失败，其次按未更新时长排序。标识用于在部署机查找对应工作流。</p></section>' : "";
  return cards + '<div class="cpd-grid"><section class="panel"><h2>阶段表现</h2>' + stagesTable +
    '<p>失败率按失败 ÷（成功 + 失败）计算；澄清、补图不算失败。耗时仅统计已计时的尝试。后三行包含在发布全程内，— 表示无数据。</p></section>' +
    '<section class="panel"><h2>卡点与改进建议</h2><div class="cpd-signals">' + observations + '</div></section></div>' +
    '<section class="panel"><h2>分团队汇总</h2>' + breakdown +
    '<p>可交付表示工作流完成、已测且交付包存在，不等于逐用例通过率或已推送。排除已归档的未结束运行 ' + count(t.archived) + ' 条。</p></section>' + detail;
}

export function createCpdBoard({ api, escapeHtml: esc, isAdminView, periodQuery, toast, active, context }) {
  const scope = document.getElementById("cpdScope");
  const report = document.getElementById("cpdReport");
  const status = document.getElementById("cpdStamp");
  let seq = 0, org, current, busy = false;

  function reset() {
    seq++;
    report.replaceChildren();
    status.textContent = "";
    org = null;
    scope.value = "unit";
  }
  function controls(sources, team) {
    return '<details class="panel"><summary>管理上报源 · ' + esc(team) + '（仅本级）</summary>' +
      '<p>每台部署机单独创建。上报地址：<code>' + esc(location.origin) + '/api/cpd/snapshots</code></p>' +
      '<div class="cpd-form"><input id="cpdSourceName" aria-label="上报源名称" maxlength="48" placeholder="部署机别名，如 RS-01">' +
      '<button type="button" data-cpd-action="create">新建上报源</button></div>' +
      sources.map(s => '<div class="cpd-form"><b>' + esc(s.name) + '</b><code>' + esc(s.id) + '</code><span>' +
        (s.enabled ? stamp(s.last_seen) : "已停用") + '</span>' +
        '<button class="secondary" type="button" data-cpd-action="rotate" data-source="' + esc(s.id) + '">' +
        (s.enabled ? "更换令牌" : "重新启用") + '</button>' +
        (s.enabled ? '<button class="secondary" type="button" data-cpd-action="disable" data-source="' + esc(s.id) + '">停用</button>' : "") +
        '</div>').join("") + "</details>";
  }
  async function load() {
    if (!active()) return;
    if (context() !== current) reset();
    current = context();
    const ticket = ++seq;
    const valid = () => ticket === seq && current === context() && active();
    status.textContent = "正在汇总…";
    report.replaceChildren();
    try {
      const data = await api("/api/cpd/summary?" + periodQuery() + "&scope=" + scope.value);
      if (!valid()) return;
      org = data.org;
      status.textContent = data.team + " · 北京时间 · 最近接收变更：" + stamp(data.last_seen);
      report.innerHTML = reportHtml(data, esc) + (isAdminView() ? controls(data.sources, data.team) : "");
    } catch (error) {
      if (valid()) status.textContent = error.name === "AbortError" ? "" : error.message + "，请刷新重试";
    }
  }
  scope.addEventListener("change", load);
  for (const id of ["fromDate", "toDate"]) {
    document.getElementById(id).addEventListener("change", load);
  }
  report.addEventListener("click", async event => {
    const button = event.target.closest("[data-cpd-action]");
    if (!button || busy || !isAdminView() || !active() || !org || current !== context()) return;
    const action = button.dataset.cpdAction;
    const name = document.getElementById("cpdSourceName").value.trim();
    if (action === "create" && !name) return toast("请填写部署机别名");
    if (action !== "create" && !confirm("确认" + button.textContent + "？旧令牌立即失效，不影响已上报数据。")) return;
    const ticket = seq;
    busy = button.disabled = true;
    try {
      const result = await api("/api/cpd/sources", { method: "POST",
        body: JSON.stringify({ action, org, source: button.dataset.source, name }) });
      if (ticket !== seq || current !== context() || !active()) return;
      if (result.token) {
        prompt("上报源 ID：" + result.source + "。请复制下方专用令牌，仅显示一次。", result.token);
      }
      await load();
      const details = report.querySelector("details");
      if (details) details.open = true;
    } catch (error) {
      toast(error.message);
    } finally {
      busy = button.disabled = false;
    }
  });
  return { load, reset };
}
