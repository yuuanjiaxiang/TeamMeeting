// Render only the typed fields from the local snapshot. STAR descriptions are rich HTML.
function requirements(items, e) {
  return `<ul>${items.map(item => `<li>
    <div><b>${e(item.businessNo)}</b> ${e(item.name)}
      <small>${e([item.iterateName,item.process].filter(Boolean).join(" · "))}</small></div>
    ${item.children.length ? requirements(item.children,e) : ""}</li>`).join("")}</ul>`;
}

function counts(items, totals = {SR:0, AR:0}) {
  for (const item of items) {
    if (item.subType==="SR" || item.subType==="AR") totals[item.subType]++;
    counts(item.children,totals);
  }
  return totals;
}

export function sfdsDetails(doc, e) {
  const total = counts(doc.requirements);
  const meta = [doc.sfdsNo,doc.nameEn,doc.process,doc.machineVersion].filter(Boolean).map(e).join(" · ");
  return `<details class="rl-sfds-item">
    <summary><span>${e(doc.name || doc.sfdsNo)}</span>
      <span class="rl-tag">SR ${total.SR}　AR ${total.AR}</span>
      <small>${meta}</small></summary>
    ${doc.requirementsReady ? "" : '<small class="rl-error">接口标记有关联但返回空清单，等待重试</small>'}
    ${doc.requirements.length ? requirements(doc.requirements,e) : doc.requirementsReady ? "<small>尚未关联需求</small>" : ""}
  </details>`;
}

export function sfdsPanel(data, e, canRefresh=false) {
  const {items, sync, refresh} = data;
  const status = sync?.last_success ? "最近同步 "+sync.last_success.slice(0,10) : "等待首次同步";
  const matched = items.filter(d=>d.versions.length).length;
  const parts = items.map(doc => {
    const links = doc.versions.map(v => v.route
      ? `<button class="rl-link" data-trace="${v.route}">${e(v.revision)} → ${e(v.trunk)} · ${e(v.version)}</button>`
      : `<button class="rl-link" data-feature-id="${v.feature}" data-pending="${e(v.revision)}">${e(v.revision)} · 待安排</button>`);
    return `<section data-sfds-item="${e(doc.sfdsNo)}">${sfdsDetails(doc,e)}
      <div class="rl-wrap">${links.join("") || "<small>未匹配本地特性版本</small>"}</div></section>`;
  });
  const button = canRefresh ? `<button class="rl-primary" data-sfds-refresh
    ${refresh?.busy || refresh?.reason ? "disabled" : ""}>刷新特性与需求</button>` : "";
  return `<div class="rl-sfds" data-serial="${data.serial ?? ""}">
    <div class="rl-row"><b>共 ${items.length} 条特性　已匹配 ${matched}　未匹配 ${items.length-matched}</b>
      ${button}</div>
    <div class="rl-wrap"><small>${e(status)}</small>
      <small data-sync-status role="status">${refresh?.busy ? "正在同步…" : canRefresh ? e(refresh?.reason || "") : ""}</small></div>
    ${sync?.error ? `<p class="rl-error">${e(sync.error)}</p>` : ""}
    <input type="search" data-sfds-filter aria-label="筛选特性及需求" placeholder="搜索特性、版本、SFDS、SR 或 AR">
    <div class="rl-sfds-list">${parts.join("")}<p data-sfds-empty ${parts.length ? "hidden" : ""}>暂无符合条件的特性</p></div>
    </div>`;
}

export function filterSfds(input) {
  const term = input.value.trim().toLowerCase(), panel = input.closest(".rl-sfds");
  let visible = 0;
  for (const part of panel.querySelectorAll("[data-sfds-item]")) {
    part.hidden = !part.textContent.toLowerCase().includes(term);
    if (!part.hidden) visible++;
    part.querySelector("details").open = Boolean(term && !part.hidden);
  }
  panel.querySelector("[data-sfds-empty]").hidden = Boolean(visible);
}
