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

export function sfdsPanel(data, e, writable=false) {
  const {items, sync} = data;
  const status = sync?.last_success ? "最近同步 "+sync.last_success.replace("T"," ") : "等待首次同步";
  const matched = items.filter(d=>d.versions.length).length;
  const parts = items.map(doc => {
    const links = doc.versions.map(v => v.route
      ? `<button class="rl-link" data-trace="${v.route}">${e(v.revision)} → ${e(v.trunk)} · ${e(v.version)}</button>`
      : `<button class="rl-link" data-feature-id="${v.feature}" data-pending="${e(v.revision)}">${e(v.revision)} · 待安排</button>`);
    return `<section data-sfds-item>${sfdsDetails(doc,e)}
      <div class="rl-wrap">${links.join("") || "<small>未匹配本地特性版本</small>"}
      ${writable ? `<button data-from-star="${e(doc.sfdsNo)}">拉出特性</button>` : ""}</div></section>`;
  });
  return `<div class="rl-sfds">
    <div class="rl-row"><b>共 ${items.length} 条特性　已匹配 ${matched}　未匹配 ${items.length-matched}</b>
      <small>${e(status)}</small></div>
    ${sync?.error ? `<p class="rl-error">${e(sync.error)}</p>` : ""}
    <input type="search" data-sfds-filter aria-label="筛选特性及需求" placeholder="搜索特性、版本、SFDS、SR 或 AR">
    <div class="rl-sfds-list">${parts.join("")}<p data-sfds-empty ${parts.length ? "hidden" : ""}>${parts.length ? "暂无符合条件的特性" : "本团队暂无 STAR 同步记录"}</p></div>
    </div>`;
}

function flatten(items) {
  return items.flatMap(row => [row, ...flatten(row.children)]);
}

export function matchStar(docs, version, branch, name) {
  const build = /(?:^|[.-])build\d{8,}$/i;
  if (build.test(version.trim())) return null;
  const fields = [version, branch, name].map(v=>v.trim().toLowerCase()).filter(v=>v && !build.test(v));
  const keys = new Set(fields.flatMap(v=>[v,...v.split(/[./\\\s]+/)]));
  for (const field of ["sfdsNo","nameEn"]) {
    const matches = docs.filter(d=>d[field] && keys.has(d[field].toLowerCase()));
    if (matches.length) return matches.length===1 ? matches[0] : null;
  }
  return null;
}

// A manual selection is pinned to this revision. An inferred match remains automatic.
export function attachStar(form, docs, e, detail, initial) {
  const op = form.dataset.op, el = form.elements;
  if (!docs.length && !initial) return;
  const box = document.createElement("section");
  box.className = "rl-star-selector";
  const editing = op==="origin", target = op==="target";
  const revisions = detail?.revisions || [];
  box.innerHTML = `<div class="rl-row"><strong>STAR 特性</strong>
    ${editing ? `<label>子系统节点<select name="revision">${revisions.map(v=>`<option>${e(v)}</option>`).join("")}</select></label>` : ""}
    <small data-match aria-live="polite"></small></div>
    ${target ? "" : `<input type="search" data-lookup aria-label="查找 STAR 特性" placeholder="搜索中文名、英文名、SFDS、SR 或 AR 编号" autocomplete="off">
      <div data-options></div>`}
    <div data-picked></div><div data-scope></div>`;
  const fields = document.createElement("div");
  fields.className = "rl-star-fields";
  const footer = form.querySelector("footer");
  fields.append(...[...form.children].filter(node=>node!==footer));
  form.prepend(box,fields);
  const get = s=>box.querySelector(s);
  const search = get("[data-lookup]");
  const entries = docs.map(d=>[d,[d.name,d.nameEn,d.sfdsNo,...flatten(d.requirements).map(r=>r.businessNo)].join(" ").toLowerCase()]);
  let selected, manual = false;
  const filled = new Map();
  const revision = ()=>el.revision?.value;
  const existing = ()=>docs.find(d=>d.versions.some(v=>v.feature===detail.feature.id && v.revision===revision()));
  function scope() {
    const items = new Map(flatten(selected?.requirements || []).filter(r=>r.subType==="SR").map(r=>[r.businessNo,r]));
    get("[data-scope]").innerHTML = !items.size || !el.target?.value ? "" :
      `<strong>本包计划需求</strong><div class="rl-star-range">${[...items.values()].map(r=>`
        <label><input type="checkbox" name="starSR" checked value="${e(r.businessNo)}"><b>${e(r.businessNo)}</b> ${e(r.name)}</label>`).join("")}</div>`;
  }
  function pick(doc, pinned=false, fill=false) {
    selected = doc;
    manual = pinned;
    if (search) { search.value = ""; get("[data-options]").replaceChildren(); }
    if (fill && op==="fork") {
      for (const [key,value] of Object.entries({name:doc?.name,branch:doc?.nameEn,subsystem:doc?.teamSystem || doc?.subSystem})) {
        const input = el.namedItem(key);
        if (!input.value || input.value===filled.get(key)) {
          input.value = (value || "").slice(0,160);
          filled.set(key,input.value);
        }
      }
    }
    get("[data-match]").textContent = doc ? (pinned ? "已选定" : op==="fork" ? "自动匹配" : "已关联") : pinned ? "不关联" : "未关联";
    get("[data-picked]").innerHTML = `${doc ? sfdsDetails(doc,e) : ""}
      ${doc && !target ? '<button type="button" data-unlink>解除关联</button>' : ""}`;
    scope();
  }
  function infer() {
    if (manual || op!=="fork") return;
    const match = matchStar(docs, el.version.value, el.branch.value===filled.get("branch")?"":el.branch.value,
      el.namedItem("name").value===filled.get("name")?"":el.namedItem("name").value);
    if (match!==selected) pick(match,false,true);
  }
  function results() {
    const term = search.value.trim().toLowerCase();
    const matches = entries.filter(([,words])=>words.includes(term))
      .sort(([a],[b])=>Number(b.sfdsNo.toLowerCase()===term)-Number(a.sfdsNo.toLowerCase()===term)).slice(0,12);
    get("[data-options]").innerHTML = matches.map(([d])=>`<button type="button" data-pick="${e(d.sfdsNo)}">
      <b>${e(d.name || d.nameEn)}</b><small>${e([d.sfdsNo,d.nameEn,d.machineVersion].filter(Boolean).join(" · "))}</small></button>`).join("") || "<small>没有匹配的特性</small>";
  }
  search?.addEventListener("focus",results);
  search?.addEventListener("input",results);
  search?.addEventListener("keydown",ev=>{
    if (ev.key!=="Enter") return;
    ev.preventDefault();
    if (box.querySelectorAll("[data-pick]").length===1) get("[data-pick]").click();
  });
  box.addEventListener("click",ev=>{
    const btn = ev.target.closest("button");
    if (btn?.hasAttribute("data-pick")) pick(docs.find(d=>d.sfdsNo===btn.dataset.pick),true,true);
    if (btn?.hasAttribute("data-unlink")) pick(null,true,true);
  });
  box.addEventListener("focusout",ev=>{
    if (!box.contains(ev.relatedTarget)) get("[data-options]")?.replaceChildren();
  });
  el.target?.addEventListener("change",scope);
  el.revision?.addEventListener("change",()=>pick(existing()));
  for (const k of ["version","branch","name"]) el.namedItem(k)?.addEventListener("input",infer);
  if (initial) pick(docs.find(d=>d.sfdsNo===initial),true,true);
  else if (op==="fork") infer();
  else pick(existing());
  form.addEventListener("formdata",({formData:data})=>{
    if (manual) data.set("sfdsNo",selected?.sfdsNo || "");
    if (selected && get("[name=starSR]")) {
      data.set("sfdsNo",selected.sfdsNo);
    }
  });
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
