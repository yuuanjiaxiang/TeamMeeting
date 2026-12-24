import { confirmAction } from "./ui.js";
import { today, shiftDay, period, timeline, bindTimeline, withFeaturePlans, normalizeCalendar } from "./release-timeline.js?v=20261223-compact";
import { bindPicker, changeRows, forkForm, importPanel, nodeForm, presetForm, presetRows } from "./release-planning.js?v=20261220-calendar";
import { calendarDays, dayDialog, previewDay, releaseTabs, yearView } from "./release-calendar.js?v=20261220-calendar";
import { planSource, trunkButton, trunkSettings } from "./release-trunks.js?v=20261220-calendar";
import { attachStar, filterSfds, sfdsDetails, sfdsPanel } from "./release-sfds.js?v=20261225-star";

const scopes = { plan: "计划带入", actual: "实际随包", missing: "计划未随包" };
const base = "/api/releases/";
const query = values => new URLSearchParams(values).toString();

function requireLists(data, label, ...keys) {
  if (keys.some(key => !Array.isArray(data?.[key]))) {
    throw new Error(label+"数据不完整，请刷新后重试");
  }
}

export function createReleases({ root, api, canOperate, escapeHtml: e, toast, invalidate, context }) {
  const $ = selector => root.querySelector(selector);
  const editable = () => canOperate("releases", "edit");
  const canImport = () => editable() && canOperate("releases", "create");
  const date = (value, fallback = "待定") => e(value?.slice(0,10) || fallback);
  const options = (values, selected) => values.map(v =>
    `<option ${v === selected ? "selected" : ""}>${e(v)}</option>`).join("");
  const label = n => `${e(n.trunk)} · ${e(n.version)}`;
  const featureLabel = f => f.code===f.name ? e(f.code) : `${e(f.code)} · ${e(f.name)}`;
  const badge = r => r.confirmed ? '<span class="rl-tag done">已随包</span>'
    : r.merged ? '<span class="rl-tag wait">已合入 · 未随包</span>' : '<span class="rl-tag">待合入</span>';
  const defaultDays = 84;
  let center, unbindTimeline, days = defaultDays;
  let year = null;
  let team, calendar, node, trunk = "", scope, sub, page, traceId, traceDetail, preview, timer;
  let generation = 0, pageSeq = 0, traceSeq = 0, searchSeq = 0;
  const alive = id => generation === id && team && team === context();

  function leave() {
    generation++;
    unbindTimeline?.();
    unbindTimeline = null;
    clearTimeout(timer);
    days = defaultDays;
    center = team = calendar = node = traceId = traceDetail = preview = year = null;
    trunk = "";
    $("dialog")?.close();
    root.replaceChildren();
  }

  function close() {
    traceSeq++;
    traceId = traceDetail = preview = null;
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

  function shell() {
    unbindTimeline?.();
    root.innerHTML = `<section class="rl-panel">
      <header class="rl-toolbar">${releaseTabs(false)}
        <div data-team-trunks></div>
        <div class="rl-find"><input type="search" aria-label="跨版本查找" maxlength="100" placeholder="搜索版本、分支、特性、SFDS、SR 或问题单号"><div class="rl-results"></div></div>
        <div class="rl-actions">
          ${editable() ? '<button data-strategy>验证策略</button>' : ""}
          ${canImport() ? `<button data-import="plan">导入排期</button><button data-import="tickets">导入工单关联</button>
            <button class="rl-primary" data-preset>＋ 预设版本</button>` : ""}
        </div>
      </header>
      <div class="rl-controls">
        <select aria-label="版本分支" data-trunk><option value="">全部分支</option></select>
        <button data-step="-1" aria-label="上一时段" title="上一时段">‹</button>
        <strong class="rl-range" aria-live="polite"></strong>
        <button data-step="1" aria-label="下一时段" title="下一时段">›</button>
        <button data-today>今天</button>
        <select data-span aria-label="显示时长">${[28,56,84].map(v=>`<option value="${v}">${v/7} 周</option>`).join("")}</select>
        <button data-sfds>特性库</button>
        <small class="rl-count"></small><small class="rl-key" hidden><b></b>拉出<b></b>转测<i></i>已合入<i></i>计划合入</small>
      </div>
      <div class="rl-view" role="region" tabindex="0" aria-label="版本分支图，按左右方向键查看更早或更晚的版本"></div>
      </section><section class="rl-detail"></section><dialog></dialog>`;
    $("dialog").addEventListener("cancel", ev => { ev.preventDefault(); close(); });
    const view = $(".rl-view");
    let highlighted = "";
    function highlight(ev) {
      const fork = ev.target.closest("[data-highlight]");
      if (!fork || fork.contains(ev.relatedTarget)) return;
      const next = ev.type==="pointerover" || ev.type==="focusin" ? fork : ev.relatedTarget?.closest?.("[data-highlight]");
      const feature = next && view.contains(next) ? next.dataset.highlight : "";
      if (feature === highlighted && (!feature || next.classList.contains("is-active"))) return;
      highlighted = feature;
      const svg = view.querySelector(".rl-forks");
      if (!svg) return;
      svg.classList.toggle("is-tracing",Boolean(feature));
      for (const path of svg.children) {
        path.classList.toggle("is-active",Boolean(feature) && (path.dataset.fork || path.dataset.owner)===feature);
      }
      view.querySelectorAll("[data-highlight].is-active, .rl-node.is-active").forEach(item=>item.classList.remove("is-active"));
      if (!feature) return;
      view.querySelectorAll(`[data-highlight="${feature}"]`).forEach(item=>item.classList.add("is-active"));
      const lane = calendar.trunks.find(t=>t.code===-Number(feature));
      if (lane) for (const id of new Set([lane.origin,...lane.routes.map(r=>r.target)])) {
        view.querySelector(`[data-node="${id}"]`)?.classList.add("is-active");
      }
    }
    for (const event of ["pointerover","pointerout","focusin","focusout"]) view.addEventListener(event,highlight);
    unbindTimeline = bindTimeline(view, delta => {
      if (calendar && team === context()) load(shiftDay(center,delta),null,Math.sign(delta)).catch(error);
    }, () => { if (calendar && node) draw(node.id); },
    (code,day) => openPreset(code,day).catch(error));
  }

  async function loadYear(next, focusDay) {
    hideSearch();
    close();
    unbindTimeline?.();
    unbindTimeline = null;
    const id = ++generation;
    if (!year) {
      calendar = null;
      root.innerHTML = `<section class="rl-panel rl-year"></section><dialog></dialog>`;
      $("dialog").addEventListener("cancel", ev => { ev.preventDefault(); close(); });
    }
    year = next;
    const panel = $(".rl-year");
    panel.setAttribute("aria-busy","true");
    panel.innerHTML = `<header class="rl-bar">${releaseTabs(true)}</header>
      <div class="rl-empty">正在读取 ${year} 年的版本日历…</div>`;
    try {
      const data = await api(base+"year?"+query({year}));
      if (!alive(id)) return;
      requireLists(data,"版本日历","trunks","nodes","feature_plans","milestones");
      if (data.year!==String(year)) throw new Error("日历年份不匹配，请重新加载");
      calendar = {...data, days:calendarDays(data)};
      panel.innerHTML = yearView(year,calendar.days,today(),e,canOperate("releases","create"),
        trunkButton(data.team,canImport(),e));
      if (focusDay) {
        panel.querySelector(`[data-cal-day="${focusDay}"]`)?.focus();
        previewDay(root,null);
      }
    } catch (err) {
      if (!alive(id)) return;
      panel.innerHTML = `<header class="rl-bar">${releaseTabs(true)}</header>
        <div class="rl-empty">无法读取版本日历 <button data-year="${year}">重新加载</button></div>`;
      throw err;
    } finally {
      if (alive(id)) panel.removeAttribute("aria-busy");
    }
  }

  function openDay(day,item) {
    previewDay(root,null);
    const rights = {edit:editable(), create:canOperate("releases","create"),
      remove:canOperate("releases","delete"), preset:canImport()};
    const {title,content} = dayDialog(day,calendar,rights,e,item);
    show(title,content);
    if (item) $('.rl-mark input[name="label"]').focus();
  }

  function draw(selected, edge=0) {
    const view = $(".rl-view");
    const {range, trunks} = calendar;
    view.dataset.days = calendar.position.days;
    const focus = view.contains(document.activeElement) ? document.activeElement.dataset.node : null;
    view.innerHTML = trunks.length ? timeline(calendar, selected, range, today(), e, view.clientWidth,canImport())
      : `<div class="rl-empty">本团队暂无转测计划
        ${canImport() ? '<button data-download="1">下载转测示例</button>' : ""}</div>`;
    const item = view.querySelector('.rl-node[aria-pressed="true"]')?.parentElement;
    if (!item) return;
    const pos = item.getBoundingClientRect(), box = view.getBoundingClientRect();
    if (edge) view.scrollLeft = edge>0 ? view.scrollWidth : 0;
    else {
      view.scrollTop += pos.top-box.top-view.clientHeight/2;
      const right = $(".rl-outcomes")?.offsetWidth || 0;
      const left = $(".rl-names").offsetWidth;
      view.style.scrollPaddingInline = `${left+12}px ${right+12}px`;
      const center = (view.clientWidth+left-right)/2;
      const desired = view.scrollLeft+pos.left-box.left-center;
      const maxScroll = view.scrollWidth-view.clientWidth;
      view.scrollLeft = desired < 40 ? 0 : desired > maxScroll-40 ? maxScroll : desired;
    }
    if (focus) (view.querySelector(`[data-node="${focus}"]`) || view).focus({preventScroll:true});
  }

  async function load(target, preferred = null, edge=0) {
    if (team !== context()) leave();
    team = context();
    if (!team) return;
    if (year && !target) return loadYear(year);
    year = null;
    hideSearch();
    close();
    if (!$(".rl-view") || Boolean($("[data-strategy]")) !== editable()
        || Boolean($("[data-import]")) !== canImport()) {
      calendar = null;
      shell();
    }
    const id = ++generation;
    const view = $(".rl-view");
    const now = today();
    center = target || center || now;
    const range = period(center, days);
    const requested = {center, days, trunk};
    view.setAttribute("aria-busy","true");
    if (!calendar) view.innerHTML = '<div class="rl-empty">正在读取版本排期…</div>';
    $(".rl-range").textContent = range.from+"  —  "+range.to;
    $("[data-span]").value = String(days);
    let data;
    try {
      const response = await api(base+"calendar?"+query({...range, trunk, graph:1}));
      if (!alive(id)) return;
      data = normalizeCalendar(response,range,trunk);
    } catch (err) {
      if (!alive(id)) return;
      view.removeAttribute("aria-busy");
      view.firstElementChild?.style.removeProperty("--drag");
      if (!calendar) view.innerHTML = '<div class="rl-empty">无法读取排期 <button data-retry>重新加载</button></div>';
      else {
        ({center,days,trunk} = calendar.position);
        $(".rl-range").textContent = calendar.range.from+"  —  "+calendar.range.to;
        $("[data-trunk]").value = trunk;
        $("[data-span]").value = String(days);
      }
      throw err;
    }
    calendar = {...withFeaturePlans(data), range, position:requested};
    $("[data-team-trunks]").innerHTML = trunkButton(data.team,canImport(),e);
    $("[data-trunk]").innerHTML = '<option value="">全部分支</option>'+data.trunks.map(t=>
      `<option value="${e(t.code)}" ${t.code===trunk?"selected":""}>${e(t.code)}${t.inherit_from?" · 继承":""}</option>`).join("");
    const branchCount = calendar.trunks.filter(t=>t.feature).length;
    $(".rl-key").hidden = !calendar.trunks.some(t=>t.routes?.length);
    $(".rl-count").textContent = data.forks && branchCount
      ? `主干版本 ${data.nodes.length} · 特性分支 ${branchCount}`
      : data.feature_plans.length
      ? `主干版本 ${data.nodes.length} · 特性版本 ${data.feature_plans.length}`
      : `${new Set(data.nodes.map(n=>n.trunk)).size} 个分支 · ${data.nodes.length} 个版本`;
    const anchor = Date.parse(center);
    const keep = preferred ?? (target && !edge ? null : node?.id);
    let selected = null, nearest = Infinity;
    for (const n of calendar.nodes) {
      if (n.id === keep) { selected = n; break; }
      const distance = Math.abs(Date.parse(n.stamp.slice(0,10))-anchor);
      if (distance < nearest || (distance === nearest && n.planned > selected.planned)) {
        selected = n;
        nearest = distance;
      }
    }
    view.removeAttribute("aria-busy");
    draw(selected?.id,edge);
    if (!selected) {
      node = null;
      $(".rl-detail").replaceChildren();
      return;
    }
    await selectNode(selected, !preferred && node?.id === selected.id);
  }

  async function expand(btn) {
    const g = generation;
    const origin = calendar.nodes.find(n=>n.id === +btn.dataset.branches);
    if (origin.forkCount) {
      show(label(origin)+" · 拉出的特性分支", `<div class="rl-twigs">${origin.forks.map(({fork:f,routes}) =>
        `<button data-feature-id="${f.feature}"><b>${featureLabel(f)}</b>
          <small>${e(f.branch)} · 拉出 ${date(f.forked_at, "待补录")}</small>
          ${routes.map(r=>`<small>${e(r.trunk)} · ${e(r.main_version)} · ${r.merged?"已合入 "+date(r.merged):"计划合入 "+date(r.plan)}</small>`).join("")}
        </button>`).join("")}</div>`);
      return;
    }
    btn.disabled = true;
    try {
      const data = await api(base+"branches?"+query({id:origin.id}));
      if (!alive(g) || !btn.isConnected) return;
      requireLists(data,"特性分支","branches");
      if (data.serial !== calendar.serial) return load();
      show(label(origin)+" · 特性分支", `<div class="rl-twigs">${data.branches.map(f =>
        `<button ${f.route ? `data-trace="${f.route}"` : `data-feature-id="${f.id}"`}>
          <b>${e(f.branch)}</b><small>${f.feature_test_plan ?
            (f.branch===f.revision ? "" : e(f.revision)+" · ")+"转测 "+date(f.feature_test_plan) : featureLabel(f)}</small></button>`).join("")}</div>`);
    } finally { btn.disabled = false; }
  }

  function schedule(n) {
    const source = !n.route && n.follow_test_plan!=null ? planSource(calendar.trunks,n) : "";
    const planned = n.test_plan ? `<strong>预计转测 ${date(n.test_plan)}${source?" · "+source:""}</strong>` : "";
    const tested = n.tested ? `<span>实际转测 ${date(n.tested)}</span>` : "";
    const packPlan = n.pack_plan ? `<span>计划出包 ${date(n.pack_plan)}</span>` : "";
    const packed = n.packed ? `<span>实际出包 ${date(n.packed)}</span>` : "";
    const dates = planned+tested+packPlan+packed;
    return dates ? `<div class="rl-date">${dates}</div>` : "";
  }

  async function selectNode(next, retain = false) {
    node = next;
    if (!retain) { scope = "plan"; sub = ""; page = 1; }
    $('.rl-node[aria-pressed="true"]')?.setAttribute("aria-pressed","false");
    $(`[data-node="${node.id}"]`).setAttribute("aria-pressed","true");
    if (node.route) {
      pageSeq++;
      const targetDate = node.target_stamp || node.main_test_plan;
      const source = node.origin && node.origin_stamp ? `<button data-jump="${node.origin}" data-stamp="${node.origin_stamp.slice(0,10)}">
        拉出自 ${e(node.origin_trunk)} · ${e(node.origin_version)}</button>` : "";
      $(".rl-detail").innerHTML = `<div class="rl-summary">
        <h2>特性分支 · ${e(node.version)}</h2><div class="rl-date"><span>拉出 ${date(node.forked_at, "待补录")}</span>
          <span>预计转测 ${date(node.stamp)}</span><strong>${node.merged ? "实际合入 "+date(node.merged) : "计划合入 "+date(node.plan)}</strong>${badge(node)}</div><div class="rl-wrap">${source}
        ${targetDate ? `<button data-jump="${node.target}" data-stamp="${targetDate.slice(0,10)}">
          目标包 ${e(node.trunk)} · ${e(node.main_version)}</button>` : ""}
        <button class="rl-primary" data-trace="${node.route}">查看关联</button></div></div>`;
      return;
    }
    const inherited = (node.follow_version || node.follow_test_plan || node.follow_pack_plan)
      && calendar.trunks.some(t=>t.code===node.trunk && t.inherit_from);
    const convertible = !inherited && canImport() && canOperate("releases","delete") && node.version===node.code &&
      node.test_plan && !node.status && !node.pack_plan && !node.packed && !node.tested &&
      !node.branches && !node.planned && !node.actual;
    $(".rl-detail").innerHTML = `<div class="rl-summary">
      <h2>${label(node)} <small>主干版本 · ${node.code===node.version?"":e(node.code)+" · "}${e(node.status || (node.tested ? "已转测" : node.packed ? "已出包" : "计划中"))}</small></h2>
      ${schedule(node)}${editable() ? `<div class="rl-wrap"><button data-edit-node>编辑版本</button>
        ${canImport() ? `<button data-edit-plan>批量排期</button>
          ${convertible ? '<button data-convert>转为特性分支</button>' : ""}
          <button data-fork class="rl-primary">＋ 拉出特性</button>` : ""}</div>` : ""}</div><div class="rl-list"></div>`;
    await list();
  }

  async function list() {
    const serial = ++pageSeq, g = generation;
    const data = await api(base+"package?"+query({id:node.id,scope,sub,page}));
    if (!alive(g) || serial !== pageSeq) return;
    requireLists(data,"随包清单","groups","items");
    if (data.serial !== calendar.serial) return load();
    const { groups, counts, items, size } = data;
    if (!groups.length) {
      $(".rl-list").innerHTML = node.forkCount
        ? `<div class="rl-wrap rl-origin-list"><strong>拉出的特性 · ${node.forkCount}</strong>${node.forks.map(({fork:f}) =>
          `<button data-feature-id="${f.feature}">${featureLabel(f)}</button>`).join("")}</div>`
        : '<p class="rl-none">该版本暂无关联的交付记录</p>';
      return;
    }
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
      <tbody>${items.map(r => `<tr data-row="${r.id}"><td><button class="rl-link" data-trace="${r.id}">${featureLabel(r)}</button>
      ${r.rev===r.code?"":`<small>${e(r.rev)}</small>`}${r.feature_test_plan?`<small>特性转测 ${date(r.feature_test_plan)}</small>`:""}</td><td>${e(r.subsystem)}</td><td>${e(r.source)} · ${e(r.origin_version)}</td>
      <td><small>${date(r.plan)}</small>${date(r.merged)}</td><td>${badge(r)}</td><td>${r.sr}</td><td>${r.issues}</td></tr>`).join("")}</tbody></table>
      ${items.length ? "" : '<div class="rl-empty">当前范围暂无特性</div>'}
      <footer class="rl-row"><small>共 ${total} 条交付记录</small><button data-page-no="${page-1}" ${page===1?"disabled":""}>上一页</button>
      ${page} / ${pages}<button data-page-no="${page+1}" ${page===pages?"disabled":""}>下一页</button></footer></div>`;
  }

  function ticket(link, route, related, partners) {
    const sr = link.kind === "sr";
    const peers = related.filter(x => x.ticket === link.ticket && x.id !== route.id);
    return `<article><div class="rl-row"><b>${e(link.source)} · ${e(link.number)}</b><small>${e(link.progress || "暂无进展")}</small></div>
      ${link.title === link.number ? "" : `<p>${e(link.title)}</p>`}
      ${partners?.length ? `<div class="rl-wrap rl-partners"><small>${sr ? "关联问题单" : "关联 SR"}</small>
        ${partners.map(number=>`<span class="rl-tag">${e(number)}</span>`).join("")}</div>` : ""}
      ${sr ? `<div class="rl-wrap"><span class="rl-tag">${e(link.strategy || "策略待定")}</span>
        <span>${e(link.verification || "未验证")} ${e(link.verified_node || "")}</span>
        <span>${e(link.delivery || "未交付")} ${e(link.delivered_node || "")}</span>
        ${link.evidence ? `<a target="_blank" rel="noopener noreferrer" href="${e(link.evidence)}">查看证据</a>` : ""}</div>` : ""}
      ${peers.length ? `<div class="rl-wrap"><small>其他关联</small>${peers.map(p =>
        `<button class="rl-link" data-trace="${p.id}">${e(p.code)} / ${e(p.rev)} → ${label(p)}
        ${sr ? ` · ${e(p.verification || "未验证")} · ${e(p.delivery || "未交付")}` : ""}</button>`).join("")}</div>` : ""}
      ${editable() ? `<details><summary>编辑${sr ? "SR" : "问题单"}信息</summary>
        <form data-op="ticket" data-id="${link.ticket}">
          ${peers.length ? `<small class="rl-shared">共用工单：修改将同步到 ${peers.length+1} 条关联记录，不改变各版本的验证和交付状态。</small>` : ""}
          <div class="rl-wrap"><label>编号<input name="number" required maxlength="160" value="${e(link.number)}"></label>
            <label>进展状态<input name="progress" maxlength="160" value="${e(link.progress || "")}"></label></div>
          <label>${sr ? "需求描述" : "问题单标题"}<textarea rows="2" required name="title" maxlength="1024">${e(link.title)}</textarea></label>
          <button class="rl-primary">保存工单</button></form></details>` : ""}
      ${editable() && sr ? `<details><summary>更新验证与交付</summary><form data-op="sr" data-id="${link.id}">
        <fieldset><legend>验证策略</legend>${calendar.methods.map(v =>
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
    const data = await api(base+"trace?"+query(feature ? {feature,...(pending ? {revision:pending} : {})} : {id}));
    if (!alive(g) || request !== traceSeq) return;
    requireLists(data,"关联详情","revisions","targets","links","related");
    if (data.serial !== calendar.serial) {
      await load();
      if (alive(g+1)) return trace(id, feature, pending);
      return;
    }
    traceId = id;
    traceDetail = data;
    const {feature:f, revisions, targets, links, related} = data;
    const r = targets.find(x => x.id === id);
    const title = featureLabel(f);
    const fromPlan = f.subsystem === "特性分支" && f.code === f.branch;
    const graph = `<div class="rl-row"><small>${e(f.subsystem)} / ${e(f.branch)} · 拉出 ${date(f.forked_at, "待补录")}</small>
        <div class="rl-wrap">
          ${editable() ? `<button data-edit-feature="origin">编辑特性</button>` : ""}
          ${canImport() ? '<button data-edit-feature="target">＋ 添加合入目标</button>' : ""}
        </div></div>
      <div class="rl-tree"><button data-jump="${f.origin}" data-stamp="${f.stamp?.slice(0,10) || ""}" ${f.stamp?"":"disabled"}>
        <small>拉出节点</small>${label(f)}${f.source===f.version ? "" : `<small>${e(f.source)}</small>`}</button>
        <div class="rl-revs"><small>${fromPlan ? "特性版本" : "子系统节点"}</small>${revisions.map(v => `<b class="${v === (r?.rev || pending) ? "on" : ""}">${e(v)}</b>`).join("")}</div>
        <div>${targets.map(t => `<button data-trace="${t.id}" class="${t.merged ? "merged" : ""}" aria-pressed="${id === t.id}">
          ${e(t.rev)} → ${label(t)} ${badge(t)}</button>`).join("") || "暂无目标包"}</div></div>`;
    if (feature && !pending && targets.length) return trace(targets[0].id);
    const sfds = (data.sfds || []).map(doc => sfdsDetails(doc,e)).join("");
    if (!r) return show(title, graph+sfds+`<p>${e(pending || "该特性")} 尚未安排合入，不计入任何目标包。</p>`, true);
    const sr = links.filter(x => x.kind === "sr");
    const issues = links.filter(x => x.kind === "issue");
    const numbers = new Map(links.map(l=>[l.id,l.number]));
    const partners = new Map();
    for (const {sr_link,issue_link} of data.pairs || []) {
      for (const [a,b] of [[sr_link,issue_link],[issue_link,sr_link]]) {
        if (!partners.has(a)) partners.set(a,[]);
        partners.get(a).push(numbers.get(b));
      }
    }
    show(title, graph+`
      <div class="rl-row"><h3>${label(r)}${r.code===r.version ? "" : " · "+e(r.code)}</h3>
        ${r.stamp ? `<button data-jump="${r.target}" data-stamp="${r.stamp.slice(0,10)}">查看整机包</button>` : "<small>主干待排期</small>"}</div>
      ${r.feature_test_plan ? `<div class="rl-date"><b>特性转测</b>${date(r.feature_test_plan)}<b>主干转测</b>${date(r.test_plan)}</div>` : ""}
      <div class="rl-date"><b>合入</b><span>计划 ${date(r.plan)}</span><strong>实际 ${date(r.merged)}</strong></div>${schedule(r.feature_test_plan ? {...r,test_plan:null} : r)}
      ${editable() ? `<details><summary>更新合入与随包</summary><form data-op="route" data-id="${id}">
        <label>特性预计转测<input type="datetime-local" name="feature_test_plan" value="${e(r.feature_test_plan || "")}"></label>
        <div class="rl-wrap"><label>计划合入<input type="datetime-local" name="plan" value="${e(r.plan || "")}"></label>
        <label>实际合入<input type="datetime-local" name="merged" value="${e(r.merged || "")}"></label></div>
        <div><label><input type="checkbox" name="planned" ${r.planned ? "checked" : ""}>计划带入</label>
        <label><input type="checkbox" name="confirmed" ${r.confirmed ? "checked" : ""} ${!r.packed ? "disabled" : ""}>确认随包${!r.packed ? "（待实际出包）" : ""}</label></div>
        <button class="rl-primary">保存合入记录</button></form></details>` : ""}
      ${sfds}
      ${[["SR",sr],["问题单",issues]].map(([name, records]) => `<h3>${name} · ${records.length}</h3>
        ${records.map(l => ticket(l, r, related, partners.get(l.id))).join("")}`).join("")}`, true);
  }

  function hideSearch() {
    clearTimeout(timer);
    searchSeq++;
    $(".rl-results")?.replaceChildren();
  }

  async function search(term) {
    const request = ++searchSeq, g = generation;
    const data = await api(base+"search?"+query({q:term}));
    if (!alive(g) || request !== searchSeq) return;
    requireLists(data,"搜索结果","matches");
    const {matches} = data;
    $(".rl-results").innerHTML = matches.map(m => `<button data-jump="${m.node}" data-stamp="${m.stamp?.slice(0,10) || ""}" data-open="${m.route || ""}" data-feature="${m.feature || ""}" data-rev="${e(m.rev || "")}" ${!m.stamp && !m.route && !m.feature && !canImport()?"disabled":""}>
      <b>${m.number ? e(m.number)+" · " : ""}${m.name ? featureLabel(m) : e(m.code)}</b>
      <small>${m.rev && m.rev!==m.code ? e(m.rev)+"　" : ""}${m.feature_test_plan ? "特性转测 "+date(m.feature_test_plan)+" · " : ""}${m.feature ? "待安排 · 来源 " : ""}${label(m)} · ${e(m.stamp?.slice(0,10) || "待排期")}</small></button>`).join("")
      || "<small>未找到对应版本或关联记录</small>";
  }

  const mainTrunks = () => calendar.trunks.filter(t=>!t.feature);

  async function openTrunks() {
    if (!calendar || !canImport() || $("dialog[open]")) return;
    const g = generation, request = ++traceSeq;
    const data = await api(base+"trunks");
    if (!alive(g) || request!==traceSeq || $("dialog[open]")) return;
    requireLists(data,"主干","trunks","available");
    if (data.serial!==calendar.serial) return load();
    show("主干设置 · "+e(calendar.team),trunkSettings(data,e));
  }

  async function openPreset(code,day="",action="preset",initial="") {
    const editing = action==="origin" || action==="target";
    if (!calendar || !(action==="origin" ? editable() : canImport())) return;
    if (editing ? !traceDetail : $("dialog[open]")) return;
    const g = generation;
    const request = ++traceSeq;
    const [data, star] = await Promise.all([api(base+"versions"), action==="preset" ? null : api(base+"sfds")]);
    if (!alive(g) || request !== traceSeq || (!editing && $("dialog[open]"))) return;
    requireLists(data,"主干版本","versions");
    if (data.serial !== calendar.serial) return load();
    if (action!=="preset") {
      const convert = action==="convert";
      const source = editing || initial ? null : node;
      if (!editing && !initial && (!source || source.route || source.id!==code)) return;
      if (star.serial!==calendar.serial) return load();
      if (initial && !star.items.some(d=>d.sfdsNo===initial)) return toast("特性库已更新，请刷新");
      const title = {origin:"编辑特性",target:"添加合入目标",fork:"拉出特性",convert:"转为特性分支"}[action];
      const suffix = editing ? e(traceDetail.feature.code) : initial ? "STAR" : label(source);
      show(title+" · "+suffix,forkForm(e,source,data.versions,convert,editing ? traceDetail : null,action));
      attachStar($(".rl-fork"),star.items,e,editing ? traceDetail : null,initial);
      $(".rl-fork :is([name=version],[name=origin],[name=revision])")?.focus();
      return;
    }
    const catalog = {trunks:mainTrunks(),versions:data.versions,day};
    show("预设版本",presetForm(e,code,null,[],catalog));
    bindPicker($(".rl-preset"),e,catalog);
  }

  async function editPlan() {
    const g = generation, current = node;
    const data = await api(base+"branches?"+query({id:current.id}));
    if (!alive(g) || current !== node || $("dialog[open]")) return;
    requireLists(data,"特性分支","branches");
    if (data.serial !== calendar.serial) return load();
    const features = data.branches.filter(f=>f.feature_test_plan);
    show("批量排期",presetForm(e,current.trunk,current,features,{trunks:mainTrunks()}));
  }

  async function download(sample,kind="plan") {
    const g = generation;
    const data = await api(base+"template?"+query({sample,kind}));
    if (!alive(g)) return;
    const a = document.createElement("a");
    a.href = "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,"+data.file;
    a.download = (kind==="tickets" ? "工单关联" : kind==="details" ? "版本明细" : "预计转测版本")+(sample==="1" ? "示例" : "模板")+".xlsx";
    a.click();
  }

  async function upload(file, kind) {
    if (!file) return;
    if (file.size > 8*1024*1024) throw new Error("文件超过 8 MB，请分批导入");
    const g = generation;
    const request = ++traceSeq;
    preview = null;
    show("导入预览", "正在校验工作簿…");
    try {
      await previewFile(file,kind,g,request);
    } catch (err) {
      if (!alive(g) || traceSeq !== request) return;
      show(kind==="tickets" ? "导入工单关联" : "导入排期",importPanel(kind));
      throw err;
    }
  }

  async function previewFile(file, kind, g, request) {
    const encoded = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(",")[1]);
      reader.onerror = () => reject(new Error("文件读取失败"));
      reader.readAsDataURL(file);
    });
    if (!alive(g) || traceSeq !== request) return;
    const report = await api(base+"preview", {method:"POST",body:JSON.stringify({file:encoded,kind})});
    if (!alive(g) || traceSeq !== request) return;
    requireLists(report,"导入预览","errors","changes");
    preview = {file:encoded, kind, token:report.token};
    const {created, updated, unchanged, invalid, errors, changes} = report;
    show(kind==="tickets" ? "工单关联预览" : "排期预览", `<b>${e(file.name)}</b>
      <p>新增 ${created}　更新 ${updated}　不变 ${unchanged}　错误 ${invalid}</p>
      <div class="rl-report">${errors.map(([sheet,line,field,msg]) =>
        `<p class="rl-error">${e(sheet)} · 第 ${line} 行 · ${e(field)}：${e(msg)}</p>`).join("")}
      ${changes.map(([sheet,line,name,op]) => `<p>${op === "created" ? "新增" : "更新"} · ${e(sheet)} · 第 ${line} 行　${e(name)}</p>`).join("")}</div>
      <small>最多列出 100 条错误及 50 条变化。空白项不覆盖原值。</small>
      <footer class="rl-row"><input type="file" data-kind="${kind}" accept=".xlsx" hidden><button data-choose>重新选择文件</button>
        <button data-apply class="rl-primary" ${!report.token || invalid || !(created+updated) ? "disabled" : ""}>确认导入</button></footer>`);
  }

  async function write(op, body, method) {
    const g = generation, current = traceId, seq = traceSeq;
    method ||= ["apply","preset","fork","target","inherit","trunk"].includes(op) || (op==="milestone" && !body.id) ? "POST" : "PATCH";
    const result = await api(base+op, {method, body:JSON.stringify(body)});
    if (!alive(g)) return;
    invalidate();
    toast(op === "apply" ? `导入成功：新增 ${result.created}，更新 ${result.updated}` : method==="DELETE" ? "已删除标记" : "已保存");
    if (op==="inherit" || op==="trunk") {
      trunk = op==="trunk" ? result.code : "";
      return load();
    }
    if (year) {
      const day = op==="preset" ? body.rows[0].time.slice(0,10) : body.day;
      return loadYear(day ? Number(day.slice(0,4)) : year,day);
    }
    if (op === "fork") {
      // A newly forked feature may have no transfer date or a later transfer window.
      await load(center,result.origin);
      if (!alive(g+1)) return;
      const fork = $(`.rl-fork-node[data-feature-id="${result.feature}"]`);
      if (!fork) return trace(null,result.feature);
      fork.scrollIntoView({block:"nearest",inline:"nearest"});
      fork.focus({preventScroll:true});
      return;
    }
    if (op === "target" || op === "origin") {
      const day = (result.stamp || body.time || "").slice(0,10);
      const scheduled = day && result.route;
      if (op === "target" && trunk) trunk = "";
      const outside = day && (day < calendar.range.from || day > calendar.range.to);
      await load(outside ? day : center, scheduled ? -result.route : result.origin);
      if (!alive(g+1)) return;
      const route = result.route || current;
      return route ? trace(route) : trace(null,result.feature);
    }
    if (op === "node") return load(result.stamp.slice(0,10),result.target);
    if (op === "preset") {
      if (trunk && body.rows.some(r=>!r.feature && !r.version.startsWith(trunk+" / "))) trunk = "";
      return load(body.rows[0].time.slice(0,10),result.target);
    }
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
    if ("sfds" in d) {
      const g = generation, request = ++traceSeq;
      const data = await api(base+"sfds");
      if (!alive(g) || request !== traceSeq) return;
      requireLists(data,"特性需求","items");
      show("STAR 特性库",sfdsPanel(data,e,canImport()));
      $("[data-sfds-filter]").focus();
      return;
    }
    if (d.fromStar) { close(); return openPreset(null,"","fork",d.fromStar); }
    if ("trunks" in d) return openTrunks();
    if ("annual" in d) return loadYear(year || Number((center || today()).slice(0,4)));
    if ("timeline" in d) return year ? load(center,node?.id) : load();
    if (d.year) return loadYear(+d.year);
    if (d.calDay) return openDay(d.calDay);
    if (d.calendarPreset) { close(); return openPreset("",d.calendarPreset); }
    if (d.label) {
      btn.form.elements.label.value = d.label;
      btn.form.elements.version.focus();
      return;
    }
    if (d.editMark || d.deleteMark) {
      const item = calendar.milestones.find(m=>m.id===Number(d.editMark || d.deleteMark));
      if (d.editMark) return openDay(item.day,item);
      const id = generation;
      if (!item || !await confirmAction(btn, {
        title: "删除日历标记？", detail: `将从 ${item.day} 移除「${item.label}」。`, action: "删除标记",
      }) || !alive(id)) return;
      btn.disabled = true;
      try { await write("milestone",{id:item.id,serial:calendar.serial},"DELETE"); }
      finally { btn.disabled = false; }
      return;
    }
    if ("retry" in d) return load();
    if (d.editFeature) return openPreset(null,"",d.editFeature);
    if (d.step) return load(shiftDay(center,+d.step*days));
    if ("today" in d) return load(today());
    if (d.locate) return load(d.locate);
    if (d.branches) return expand(btn);
    if (d.featureId) return trace(null, +d.featureId, d.pending);
    if ("node" in d) {
      const next = calendar.nodes.find(n => n.id === +d.node);
      if (next.forkCount) {
        const view = $(".rl-view");
        view.scrollTop += btn.getBoundingClientRect().top-view.getBoundingClientRect().top-48;
      }
      return selectNode(next);
    }
    if ("sub" in d) { sub = d.sub; page = 1; return list(); }
    if ("scope" in d) { scope = d.scope; page = 1; return list(); }
    if (d.pageNo) { page = +d.pageNo; return list(); }
    if (d.trace || d.row) return trace(Number(d.trace || d.row));
    if (d.jump) {
      const g = generation;
      if (!d.stamp) {
        hideSearch();
        if (d.open) return trace(+d.open);
        if (d.feature) return trace(null,+d.feature,d.rev);
        return openPreset("");
      }
      trunk = "";
      if ($(".rl-find input")) $(".rl-find input").value = "";
      await load(d.stamp, +d.jump);
      if (d.open && alive(g+1)) await trace(+d.open);
      if (d.feature && alive(g+1)) await trace(null, +d.feature, d.rev);
      return;
    }
    if ("strategy" in d && calendar) return show("验证策略",`<div class="rl-wrap">${calendar.methods.map(v =>
      `<span class="rl-tag">${e(v)}</span>`).join("")}</div>
      <form data-op="strategy"><label>新增策略<input name="name" maxlength="32" required></label>
      <button class="rl-primary">添加策略</button></form>`);
    if ("preset" in d) return openPreset(trunk);
    if ("fork" in d || "convert" in d) return openPreset(node.id,"","convert" in d ? "convert" : "fork");
    if ("editNode" in d && editable() && node && !node.route) return show("编辑版本 · "+label(node),nodeForm(e,node));
    if ("editPlan" in d) return editPlan();
    if ("addFeature" in d || "addMain" in d || "remove" in d) return changeRows(btn,e);
    if ("download" in d) return download(d.download,d.kind);
    if ("import" in d) return show(d.import==="tickets" ? "导入工单关联" : "导入排期",importPanel(d.import));
    if ("choose" in d) return $('input[type="file"]').click();
    if ("apply" in d && preview) {
      btn.disabled = true;
      try { await write("apply",preview); } finally { btn.disabled = false; }
    }
  }

  async function change(input) {
    if (input.matches("[data-span]")) { days = +input.value; return load(); }
    if (input.matches("[data-trunk]")) {
      trunk = input.value;
      return load();
    }
    if (input.type === "file") {
      const file = input.files[0];
      input.value = "";
      return upload(file,input.dataset.kind);
    }
  }

  root.addEventListener("click", ev => click(ev).catch(error));
  for (const type of ["mouseover","focusin","mouseout","focusout"]) {
    root.addEventListener(type, ev => {
      if (!year) return;
      const btn = ev.target.closest(".rl-cal-day");
      if (!btn || btn.contains(ev.relatedTarget) || (type==="focusin" && !btn.matches(":focus-visible"))) return;
      previewDay(root,type.endsWith("out") ? null : btn,calendar?.days,e);
    });
  }
  root.addEventListener("change", ev => change(ev.target).catch(error));
  root.addEventListener("input", ev => {
    if (ev.target.matches("[data-sfds-filter]")) return filterSfds(ev.target);
    if (!ev.target.matches(".rl-find input")) return;
    hideSearch();
    const term = ev.target.value.trim();
    if (term) timer = setTimeout(() => search(term).catch(error), 200);
  });
  root.addEventListener("keydown", ev => {
    if (ev.key === "Escape") { hideSearch(); previewDay(root,null); }
    if (ev.key === "Enter" && ev.target.matches(".rl-find input")) $(".rl-results button")?.click();
  });
  root.addEventListener("focusout", ev => {
    if (ev.target.closest(".rl-find") && !ev.relatedTarget?.closest(".rl-find")) hideSearch();
  });
  root.addEventListener("submit", ev => {
    ev.preventDefault();
    const form = ev.target, values = new FormData(form);
    const {op,id} = form.dataset;
    const body = {...Object.fromEntries(values), serial:calendar.serial};
    if (op==="inherit") {
      body.parent = +form.dataset.parent;
      body.codes = values.getAll("codes");
    }
    if (op === "preset") body.rows = presetRows(form,year ? "" : trunk);
    if (["fork","target","origin"].includes(op)) {
      if (body.sfdsNo && form.querySelector("[name=starSR]")) {
        body.sfdsScope = values.getAll("starSR");
        delete body.starSR;
      }
      if (body.origin) body.origin = Number(body.origin);
      body.target = body.target ? Number(body.target) : null;
      if (form.dataset.convert) body.convert = Number(form.dataset.convert);
    }
    if (id) body.id = +id;
    if (op === "sr") body.strategy = values.getAll("strategy").join("+");
    if (op === "route") {
      body.confirmed = values.has("confirmed");
      body.planned = values.has("planned");
    }
    const submit = form.querySelector('button:not([type="button"])');
    if (submit.disabled) return;
    submit.disabled = true;
    write(op,body).catch(error).finally(() => { submit.disabled = false; });
  });
  return {load,leave};
}
