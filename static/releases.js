const scopes = { plan: "计划带入", actual: "实际随包", missing: "计划未随包" };
const base = "/api/releases/";
const query = values => new URLSearchParams(values).toString();

export function createReleases({ root, api, canOperate, escapeHtml: e, toast, invalidate, context }) {
  const $ = selector => root.querySelector(selector);
  const editable = () => canOperate("releases", "edit");
  const canImport = () => editable() && canOperate("releases", "create");
  const date = value => e(value?.slice(5) || "待定");
  const options = (values, selected) => values.map(v =>
    `<option ${v === selected ? "selected" : ""}>${e(v)}</option>`).join("");
  const label = n => `${e(n.trunk)} · ${e(n.version)}`;
  const badge = r => r.confirmed ? '<span class="rl-tag done">已随包</span>'
    : r.merged ? '<span class="rl-tag wait">已合入 · 未随包</span>' : '<span class="rl-tag">待合入</span>';
  let team, yearData, node, trunk, scope, sub, page, traceId, preview, timer;
  let generation = 0, pageSeq = 0, traceSeq = 0, searchSeq = 0;
  const alive = id => generation === id && team && team === context();

  function leave() {
    generation++;
    clearTimeout(timer);
    team = yearData = node = traceId = preview = null;
    trunk = "";
    $("dialog")?.close();
    root.replaceChildren();
  }

  function close() {
    traceSeq++;
    traceId = preview = null;
    $("dialog")?.close();
    $("dialog")?.replaceChildren();
  }

  function show(title, content, drawer = false) {
    const dialog = $("dialog");
    dialog.className = drawer ? "rl-drawer" : "";
    dialog.innerHTML = `<header class="rl-row"><h2>${title}</h2>
      <button data-close aria-label="关闭" class="rl-x">×</button></header>
      <div class="rl-alert" role="alert"></div><div class="rl-body">${content}</div>`;
    if (!dialog.open) dialog.showModal();
  }

  function error(err) {
    if (err.name === "AbortError" || !team || team !== context()) return;
    if ($("dialog[open]")) $(".rl-alert").textContent = err.message;
    else toast(err.message);
  }

  async function load(year = "", preferred = null) {
    if (team !== context()) leave();
    team = context();
    if (!team) return;
    if (typeof year !== "string") year = "";
    close();
    const id = ++generation;
    root.innerHTML = '<div class="rl-empty">正在读取版本排期…</div>';
    const data = await api(base+"calendar?"+query({ year: year || yearData?.year || "" }));
    if (!alive(id)) return;
    if (data.years.length && !data.years.includes(data.year)) return load(data.years[0]);
    yearData = data;
    const trunks = [...new Set(data.nodes.map(n => n.trunk))];
    if (!trunks.includes(trunk)) trunk = "";
    root.innerHTML = `<section class="rl-panel">
      <header class="rl-bar"><h2>整机排期</h2>
        ${data.years.length ? `<select aria-label="年份" data-year>${options(data.years, data.year)}</select>
        <select aria-label="主干" data-trunk><option value="">全部主干</option>${options(trunks,trunk)}</select>` : ""}
        <div class="rl-find"><input type="search" aria-label="跨版本查找" maxlength="100" placeholder="搜索版本、特性、SR 或问题单号"><div class="rl-results"></div></div>
        ${editable() ? '<button data-strategy>验证策略</button>' : ""}
        ${canImport() ? `<button data-download="0">下载模板</button><button class="rl-primary" data-import>导入 Excel</button>` : ""}
      </header><div class="rl-matrix"></div>
      ${data.nodes.length ? `<footer class="rl-key"><i class="rl-tested"></i>已转测<i class="rl-packed"></i>已出包<i></i>计划中
        <span>实际随包 / 计划带入</span></footer>` : `<div class="rl-empty">本团队暂无整机版本
        ${canImport() ? '<button data-download="1">下载跨主干示例</button>' : ""}</div>`}
      </section><section class="rl-detail"></section><dialog></dialog>`;
    $("dialog").addEventListener("cancel", ev => { ev.preventDefault(); close(); });
    const visible = visibleNodes();
    const selected = visible.find(n => n.id === (preferred || node?.id))
      || visible.filter(n => n.packed).sort((a,b) => b.packed.localeCompare(a.packed) || b.planned - a.planned)[0]
      || visible[0];
    if (selected) await selectNode(selected, !preferred && node?.id === selected.id);
  }

  const visibleNodes = () => yearData.nodes.filter(n => !trunk || n.trunk === trunk);

  function matrix() {
    const rows = new Map();
    for (const n of visibleNodes()) {
      if (!rows.has(n.trunk)) rows.set(n.trunk, Array.from({length:12}, () => []));
      rows.get(n.trunk)[Number(n.stamp.slice(5,7))-1].push(n);
    }
    $(".rl-matrix").innerHTML = `<table><thead><tr><th>主干 / 月份</th>
      ${Array.from({length:12}, (_,i) => `<th>${i+1} 月</th>`).join("")}</tr></thead><tbody>
      ${[...rows].map(([code, months]) => `<tr><th><b>${e(code)}</b> ${e(months.flat()[0].model)}</th>
        ${months.map(list => `<td>${list.map(n =>
          `<button class="rl-cell ${n.tested ? "rl-tested" : n.packed ? "rl-packed" : ""}"
            data-node="${n.id}" aria-pressed="${n.id === node.id}"
            title="${label(n)} · ${e(n.code)}&#10;出包：${e(n.packed || n.pack_plan)}&#10;转测：${e(n.tested || n.test_plan || "待定")}">
            <b>${e(n.version)}</b><small>${n.actual} / ${n.planned}</small></button>`).join("") || "·"}</td>`).join("")}
        </tr>`).join("")}</tbody></table>`;
  }

  function schedule(n) {
    return ["出包","转测"].map((text,i) => {
      const actual = i ? n.tested : n.packed, plan = i ? n.test_plan : n.pack_plan;
      return `<div class="rl-date"><b>${text}</b><span title="${e(plan || "")}">计划 ${date(plan)}</span>
        <strong title="${e(actual || "")}">实际 ${date(actual)}</strong></div>`;
    }).join("");
  }

  async function selectNode(next, retain = false) {
    node = next;
    if (!retain) { scope = "plan"; sub = ""; page = 1; }
    matrix();
    $(".rl-detail").innerHTML = `<div class="rl-summary">
      <h2>${label(node)} <small>${e(node.code)} · ${e(node.status || (node.tested ? "已转测" : node.packed ? "已出包" : "计划中"))}</small></h2>
      ${schedule(node)}</div><div class="rl-list"></div>`;
    await list();
  }

  async function list() {
    const serial = ++pageSeq, g = generation;
    const data = await api(base+"package?"+query({id:node.id,scope,sub,page}));
    if (!alive(g) || serial !== pageSeq) return;
    if (data.serial !== yearData.serial) return load();
    const { groups, counts, items, size } = data;
    const all = {plan:node.planned,actual:node.actual,missing:node.missing};
    const selected = groups.find(x => x.subsystem === sub) || all;
    const total = selected[scope], pages = Math.max(1,Math.ceil(total/size));
    if (page > pages) { page = pages; return list(); }
    $(".rl-list").innerHTML = `<aside><h3>子系统 <small>${groups.length}</small></h3>
      ${[all,...groups].map(group => `<button data-sub="${e(group.subsystem || "")}" aria-pressed="${group === selected}">
        <span>${e(group.subsystem || "全部子系统")}</span><b>${group[scope]}</b></button>`).join("")}</aside>
      <div class="rl-table"><div class="rl-bar">
      ${Object.entries(scopes).map(([k,v]) => `<button data-scope="${k}" aria-pressed="${scope === k}">${v} <b>${selected[k]}</b></button>`).join("")}
      <small>SR ${counts.sr}　问题单 ${counts.issues}</small></div>
      <table><thead><tr><th>特性 / 子系统版本</th><th>子系统</th><th>来源</th><th>计划 / 实际合入</th><th>随包状态</th><th>SR</th><th>问题单</th></tr></thead>
      <tbody>${items.map(r => `<tr data-row="${r.id}"><td><button class="rl-link" data-trace="${r.id}">${e(r.code)} · ${e(r.name)}</button>
      <small>${e(r.rev)}</small></td><td>${e(r.subsystem)}</td><td>${e(r.source)} · ${e(r.origin_version)}</td>
      <td><small>${date(r.plan)}</small>${date(r.merged)}</td><td>${badge(r)}</td><td>${r.sr}</td><td>${r.issues}</td></tr>`).join("")}</tbody></table>
      ${items.length ? "" : '<div class="rl-empty">当前范围暂无特性</div>'}
      <footer class="rl-row"><small>共 ${total} 条交付记录</small><button data-page-no="${page-1}" ${page===1?"disabled":""}>上一页</button>
      ${page} / ${pages}<button data-page-no="${page+1}" ${page===pages?"disabled":""}>下一页</button></footer></div>`;
  }

  function ticket(link, route, related) {
    const sr = link.kind === "sr";
    const peers = related.filter(x => x.ticket === link.ticket && x.id !== route.id);
    return `<article><div class="rl-row"><b>${e(link.source)} · ${e(link.number)}</b><small>${e(link.progress || "暂无进展")}</small></div>
      <p>${e(link.title)}</p>
      ${sr ? `<div class="rl-wrap"><span class="rl-tag">${e(link.strategy || "策略待定")}</span>
        <span>${e(link.verification || "未验证")} ${e(link.verified_node || "")}</span>
        <span>${e(link.delivery || "未交付")} ${e(link.delivered_node || "")}</span>
        ${link.evidence ? `<a target="_blank" rel="noopener noreferrer" href="${e(link.evidence)}">查看证据</a>` : ""}</div>` : ""}
      ${peers.length ? `<div class="rl-wrap"><small>其他关联</small>${peers.map(p =>
        `<button class="rl-link" data-trace="${p.id}">${e(p.code)} / ${e(p.rev)} → ${label(p)}
        ${sr ? ` · ${e(p.verification || "未验证")} · ${e(p.delivery || "未交付")}` : ""}</button>`).join("")}</div>` : ""}
      ${editable() && sr ? `<details><summary>更新验证与交付</summary><form data-op="sr" data-id="${link.id}">
        <fieldset><legend>验证策略</legend>${yearData.methods.map(v =>
          `<label><input type="checkbox" name="strategy" value="${e(v)}" ${link.strategy?.split("+").includes(v) ? "checked" : ""}>${e(v)}</label>`).join("")}</fieldset>
        <div class="rl-wrap"><label>验证状态<select name="verification">${options(["未验证","验证中","已验证"],link.verification)}</select></label>
        <label>${e(route.trunk)} 验证节点编码<input name="verified_node" maxlength="160" value="${e(link.verified_node || route.code)}"></label>
        <label>交付状态<select name="delivery">${options(route.confirmed ? ["未交付","已交付"] : ["未交付"], link.delivery)}</select></label></div>
        <label>证据链接<input type="url" maxlength="1024" name="evidence" value="${e(link.evidence || "")}"></label>
        <button class="rl-primary">保存 SR</button></form></details>` : ""}
      </article>`;
  }

  async function trace(id, feature = null, pending = "") {
    const g = generation, request = ++traceSeq;
    const data = await api(base+"trace?"+query(feature ? {feature} : {id}));
    if (!alive(g) || request !== traceSeq) return;
    if (data.serial !== yearData.serial) {
      await load();
      if (alive(g+1)) return trace(id, feature, pending);
      return;
    }
    traceId = id;
    const {feature:f, revisions, targets, links, related} = data;
    const r = targets.find(x => x.id === id);
    const title = `${e(f.code)} · ${e(f.name)}`;
    const graph = `<small>${e(f.subsystem)} / ${e(f.branch)}</small>
      <div class="rl-tree"><button data-jump="${f.origin}" data-year-of="${f.stamp.slice(0,4)}"><small>拉出节点</small>${label(f)}<small>${e(f.source)}</small></button>
        <div class="rl-revs"><small>子系统节点</small>${revisions.map(v => `<b class="${v === (r?.rev || pending) ? "on" : ""}">${e(v)}</b>`).join("")}</div>
        <div>${targets.map(t => `<button data-trace="${t.id}" class="${t.merged ? "merged" : ""}" aria-pressed="${id === t.id}">
          ${e(t.rev)} → ${label(t)} ${badge(t)}</button>`).join("") || "暂无目标包"}</div></div>`;
    if (!r) return show(title, graph+`<p>${e(pending)} 尚未安排合入，不计入任何目标包。</p>`, true);
    const sr = links.filter(x => x.kind === "sr");
    const issues = links.filter(x => x.kind === "issue");
    show(title, graph+`
      <div class="rl-row"><h3>${label(r)} · ${e(r.code)}</h3>
        <button data-jump="${r.target}" data-year-of="${r.stamp.slice(0,4)}">查看整机包</button></div>
      <div class="rl-date"><b>合入</b><span>计划 ${e(r.plan || "待定")}</span><strong>实际 ${e(r.merged || "待定")}</strong></div>${schedule(r)}
      ${editable() ? `<details><summary>更新合入与随包</summary><form data-op="route" data-id="${id}">
        <div class="rl-wrap"><label>计划合入<input type="datetime-local" name="plan" value="${e(r.plan || "")}"></label>
        <label>实际合入<input type="datetime-local" name="merged" value="${e(r.merged || "")}"></label></div>
        <label><input type="checkbox" name="confirmed" ${r.confirmed ? "checked" : ""} ${!r.packed ? "disabled" : ""}>确认随包${!r.packed ? "（待实际出包）" : ""}</label>
        <button class="rl-primary">保存合入记录</button></form></details>` : ""}
      ${[["SR",sr],["问题单",issues]].map(([name, records]) => `<h3>${name} · ${records.length}</h3>
        ${records.map(l => ticket(l, r, related)).join("")}`).join("")}`, true);
  }

  function hideSearch() {
    clearTimeout(timer);
    searchSeq++;
    $(".rl-results")?.replaceChildren();
  }

  async function search(term) {
    const request = ++searchSeq, g = generation;
    const { matches } = await api(base+"search?"+query({q:term}));
    if (!alive(g) || request !== searchSeq) return;
    $(".rl-results").innerHTML = matches.map(m => `<button data-jump="${m.node}" data-year-of="${m.stamp.slice(0,4)}" data-open="${m.route || ""}" data-feature="${m.feature || ""}" data-rev="${e(m.rev || "")}">
      <b>${m.number ? e(m.number)+" · " : ""}${e(m.code)} ${e(m.name || "")}</b>
      <small>${e(m.rev || "")}　${m.feature ? "待安排 · 来源 " : ""}${label(m)} · ${e(m.stamp.slice(0,10))}</small></button>`).join("")
      || "<small>未找到对应版本或关联记录</small>";
  }

  async function download(sample) {
    const g = generation;
    const data = await api(base+"template?sample="+sample);
    if (!alive(g)) return;
    const a = document.createElement("a");
    a.href = "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,"+data.file;
    a.download = sample === "1" ? "跨主干示例.xlsx" : "版本管理模板.xlsx";
    a.click();
  }

  async function upload(file) {
    if (!file) return;
    if (file.size > 8*1024*1024) throw new Error("文件超过 8 MB，请分批导入");
    const g = generation;
    const request = ++traceSeq;
    show("导入预览", "正在校验工作簿…");
    const encoded = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(",")[1]);
      reader.onerror = () => reject(new Error("文件读取失败"));
      reader.readAsDataURL(file);
    });
    if (!alive(g) || traceSeq !== request) return;
    const report = await api(base+"preview", {method:"POST",body:JSON.stringify({file:encoded})});
    if (!alive(g) || traceSeq !== request) return;
    preview = {file:encoded, token:report.token};
    const {created, updated, unchanged, invalid, errors, changes} = report;
    show("导入预览", `<b>${e(file.name)}</b>
      <p>新增 ${created}　更新 ${updated}　不变 ${unchanged}　错误 ${invalid}</p>
      <div class="rl-report">${errors.map(([sheet,line,field,msg]) =>
        `<p class="rl-error">${e(sheet)} · 第 ${line} 行 · ${e(field)}：${e(msg)}</p>`).join("")}
      ${changes.map(([sheet,line,name,op]) => `<p>${op === "created" ? "新增" : "更新"} · ${e(sheet)} · 第 ${line} 行　${e(name)}</p>`).join("")}</div>
      <small>最多列出 100 条错误及 50 条变化。空白项不覆盖原值。</small>
      <footer class="rl-row"><button data-close>取消</button>
        <button data-apply class="rl-primary" ${invalid || !(created+updated) ? "disabled" : ""}>确认导入</button></footer>`);
  }

  async function write(op, body) {
    const g = generation, current = traceId, seq = traceSeq;
    const result = await api(base+op, {method:op === "apply" ? "POST" : "PATCH", body:JSON.stringify(body)});
    if (!alive(g)) return;
    invalidate();
    toast(op === "apply" ? `导入成功：新增 ${result.created}，更新 ${result.updated}` : "已保存");
    const reopen = current && seq === traceSeq;
    await load();
    if (reopen && alive(g+1)) await trace(current);
  }

  async function click(ev) {
    const btn = ev.target.closest("button, [data-row]");
    if (!ev.target.closest(".rl-find")) hideSearch();
    if (!btn || btn.type === "submit" && btn.form) return;
    const d = btn.dataset;
    if ("close" in d) return close();
    if ("node" in d) return selectNode(yearData.nodes.find(n => n.id === +d.node));
    if ("sub" in d) { sub = d.sub; page = 1; return list(); }
    if ("scope" in d) { scope = d.scope; page = 1; return list(); }
    if (d.pageNo) { page = +d.pageNo; return list(); }
    if (d.trace || d.row) return trace(Number(d.trace || d.row));
    if (d.jump) {
      const g = generation;
      trunk = "";
      await load(d.yearOf, +d.jump);
      if (d.open && alive(g+1)) await trace(+d.open);
      if (d.feature && alive(g+1)) await trace(null, +d.feature, d.rev);
      return;
    }
    if ("strategy" in d) return show("验证策略",`<div class="rl-wrap">${yearData.methods.map(v =>
      `<span class="rl-tag">${e(v)}</span>`).join("")}</div>
      <form data-op="strategy"><label>新增策略<input name="name" maxlength="32" required></label>
      <button class="rl-primary">添加策略</button></form>`);
    if ("download" in d) return download(d.download);
    if ("import" in d) return show("导入 Excel",`<p>六张工作表 · .xlsx · 最大 8 MB</p>
      <div class="rl-wrap"><button data-download="0">下载模板</button><button data-download="1">下载跨主干示例</button>
      <input type="file" accept=".xlsx" hidden><button class="rl-primary" data-choose>选择文件并预览</button></div>`);
    if ("choose" in d) return $('input[type="file"]').click();
    if ("apply" in d && preview) {
      btn.disabled = true;
      try { await write("apply",preview); } finally { btn.disabled = false; }
    }
  }

  async function change(input) {
    if (input.matches("[data-year]")) return load(input.value);
    if (input.matches("[data-trunk]")) {
      trunk = input.value;
      const visible = visibleNodes();
      return selectNode(visible.includes(node) ? node : visible[0]);
    }
    if (input.type === "file") {
      const file = input.files[0];
      input.value = "";
      return upload(file);
    }
  }

  root.addEventListener("click", ev => click(ev).catch(error));
  root.addEventListener("change", ev => change(ev.target).catch(error));
  root.addEventListener("input", ev => {
    if (ev.target.type !== "search") return;
    hideSearch();
    const term = ev.target.value.trim();
    if (term) timer = setTimeout(() => search(term).catch(error), 200);
  });
  root.addEventListener("keydown", ev => {
    if (ev.key === "Escape") hideSearch();
    if (ev.key === "Enter" && ev.target.type === "search") $(".rl-results button")?.click();
  });
  root.addEventListener("focusout", ev => {
    if (ev.target.closest(".rl-find") && !ev.relatedTarget?.closest(".rl-find")) hideSearch();
  });
  root.addEventListener("submit", ev => {
    ev.preventDefault();
    const form = ev.target, values = new FormData(form);
    const {op,id} = form.dataset;
    const body = {...Object.fromEntries(values), serial:yearData.serial};
    if (id) body.id = +id;
    if (op === "sr") body.strategy = values.getAll("strategy").join("+");
    if (op === "route") body.confirmed = values.has("confirmed");
    const submit = form.querySelector("button");
    if (submit.disabled) return;
    submit.disabled = true;
    write(op,body).catch(error).finally(() => { submit.disabled = false; });
  });
  return {load,leave};
}
