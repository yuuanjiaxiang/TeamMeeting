// Round-trip the original timestamp on edits that do not change the calendar day.
export function dateAttrs(e, value) {
  return `value="${e(value?.slice(0,10) || "")}" data-original="${e(value || "")}"`;
}

export function datePayload(input) {
  const original=input.dataset?.original;
  return original && input.value===original.slice(0,10) ? original : input.value;
}

// Both direct entry and the two-column worksheet describe a sequence of
// packages, each followed by zero or more feature versions.
function versionRow(feature, e, existing, selection) {
  const type = feature ? "特性" : "主干";
  const version = feature ? existing?.revision : existing?.version;
  const time = (feature ? existing?.feature_test_plan : existing?.test_plan) || selection?.time;
  const code = feature ? existing?.code : existing?.trunk || selection?.trunk;
  const name = selection?.label || type;
  return `<div class="rl-entry ${feature ? "rl-child" : ""}" data-level="${feature ? "feature" : "main"}">
    <span title="${e(name)}">${e(name)}${!feature && existing?.code && existing.code!==version
      ? `<small>${e(existing.code)}</small>` : ""}</span>
    <input type="text" data-version aria-label="${type}版本号" maxlength="160" required pattern=".*\\S.*"
      placeholder="${feature ? "V1.1-F01" : "V1.1"}" value="${e(version || "")}"
      ${code ? `data-code="${e(code)}"` : ""}
      ${existing ? `readonly title="${e(code)}"` : ""}
      ${!feature && existing?.id ? `data-node-id="${existing.id}"` : ""}>
    <input type="date" data-time aria-label="${type}转测日期" required
      ${dateAttrs(e,time)}>
    ${existing && !selection ? "" : `<button type="button" aria-label="移除${type}行" title="移除${type}行" data-remove>×</button>`}
  </div>`;
}

function group(e, existing, features=[], selection) {
  return `<section class="rl-group">
    ${versionRow(false,e,existing,selection)}
    ${features.map(f=>versionRow(true,e,f)).join("")}
    <button type="button" class="rl-link" data-add-feature>＋ 添加特性</button>
  </section>`;
}

function branchLabel(branch) {
  return branch.name && branch.name!==branch.code ? branch.name+" · "+branch.code : branch.code;
}

export function nodeForm(e, node) {
  const time = (key, label) => `<label>${label}<input type="date" name="${key}"
    ${dateAttrs(e,node[key])}></label>`;
  return `<form class="rl-fork" data-op="node" data-id="${node.id}">
    <div class="rl-wrap">
      <label>版本号<input required name="version" maxlength="160" value="${e(node.version)}"></label>
      <label>状态<input name="status" maxlength="160" placeholder="按实际出包、转测日期显示" value="${e(node.status || "")}"></label>
    </div>
    <div class="rl-wrap">${time("pack_plan","计划出包")}${time("packed","实际出包")}</div>
    <div class="rl-wrap">${time("test_plan","计划转测")}${time("tested","实际转测")}</div>
    <footer class="rl-row"><button type="button" data-close>取消</button>
      <button type="submit" class="rl-primary">保存版本</button></footer></form>`;
}

function localDay() {
  const now=new Date();
  return new Date(now-now.getTimezoneOffset()*60000).toISOString().slice(0,10);
}

function targetFields(e, trunks, versions, required, concrete, current={}) {
  const codes = new Map(trunks.map(t=>[t.code,branchLabel(t)]));
  for (const v of versions) if (!codes.has(v.trunk)) codes.set(v.trunk,v.trunk);
  return `<div class="rl-wrap"><label>预计合入分支<select name="trunk" data-destination ${required?"required":""}>
      ${current.merged?"":`<option value="">${required?"请选择目标分支":"暂不安排"}</option>`}
      ${[...codes].filter(([c])=>!current.merged || c===current.trunk).map(([c,label])=>
        `<option value="${e(c)}" ${c===current.trunk?"selected":""}>${e(label)}</option>`).join("")}</select></label>
    <label>目标版本${concrete?"":"（可后补）"}<select name="target" ${concrete?"required":""}>
      <option value="">${concrete?"请选择版本":"版本待定"}</option>
      ${versions.map(v=>`<option value="${v.id}" data-trunk-code="${e(v.trunk)}" ${current.trunk===v.trunk?"":"hidden disabled"}>
        ${e(v.version)}${v.code!==v.version?" · "+e(v.code):""}${v.test_plan?"　"+e(v.test_plan.slice(0,10)):""}</option>`).join("")}
    </select></label></div>`;
}

export function changeDestination(input) {
  const target=input.form.elements.target;
  target.value="";
  for (const opt of target.querySelectorAll("[data-trunk-code]")) {
    opt.hidden=opt.disabled=opt.dataset.trunkCode!==input.value;
  }
}

export function mergeForm(e, n, trunks, versions, actual) {
  const field=(key,label,value,required=false)=>`<label>${label}<input type="date" name="${key}"
    ${dateAttrs(e,value)} ${required?"required":""}></label>`;
  const hidden=key=>n[key]?`<input type="hidden" name="${key}" value="1">`:"";
  return `<form class="rl-fork" data-op="${n.intent?"intent":"route"}" data-id="${n.intent || n.route}">
    ${n.intent?targetFields(e,trunks,versions,true,false,n):
      `<b>目标　${e(n.trunk)} · ${e(n.main_version)}</b>${hidden("planned")}${hidden("confirmed")}`}
    <div class="rl-wrap">${field("plan","预计合入日期",n.plan)}
    ${field("merged","实际合入日期",n.merged || (actual?localDay():""),actual || n.confirmed)}</div>
    ${field("feature_test_plan","特性预计转测日期",n.feature_test_plan)}
    <small>填入实际合入日期后，橙色虚线会变为绿色实线。原计划保留，随包状态单独确认。</small>
    <footer class="rl-row"><button type="button" data-close>取消</button>
      <button type="submit" class="rl-primary">${actual?"确认实际合入":"保存合入记录"}</button></footer></form>`;
}

export function forkForm(e, current, versions, convert, detail=null, action="fork", trunks=[]) {
  const choices = versions.filter(n=>!convert || n.id!==current.id);
  const same = choices.filter(n=>n.trunk===current?.trunk);
  const option = n => `<option value="${n.id}"${detail?.feature.origin===n.id && action==="origin"?" selected":""}>${e(n.trunk)} · ${e(n.version)}${n.code!==n.version ? " ("+e(n.code)+")" : ""}${n.test_plan ? "　"+e(n.test_plan.slice(0,10)) : ""}</option>`;
  const source = `<div class="rl-wrap"><label>拉出节点<select name="origin" required>
    ${current && !convert ? option(current) : '<option value="">选择来源版本</option>'+(convert?same:choices).map(option).join("")}
    </select></label><label>实际拉出日期<input name="forked_at" type="date" ${action==="origin"?"":"required"}
      ${dateAttrs(e,detail?.feature.forked_at || (action==="fork"?localDay():""))}></label></div>`;
  const returns = targetFields(e,trunks,choices,convert || action==="target",convert)+`
    <div class="rl-wrap"><label>预计合入日期<input name="plan" type="date"></label>
      <label>实际合入日期（已合入时填）<input name="merged" type="date"></label></div>`;
  const footer = title=>`<footer class="rl-row"><button type="button" data-close>取消</button>
    <button type="submit" class="rl-primary">${title}</button></footer>`;
  if (action==="origin") return `<form class="rl-fork" data-op="origin" data-id="${detail.feature.id}">
    <label>特性名称<input name="name" maxlength="160" required value="${e(detail.feature.name)}"></label>
    <div class="rl-wrap">
      <label>子系统<input name="subsystem" maxlength="160" required value="${e(detail.feature.subsystem)}"></label>
      <label>分支名<input name="branch" maxlength="160" required value="${e(detail.feature.branch)}"></label>
    </div>
    ${source}${footer("保存特性")}</form>`;
  if (action==="target") return `<form class="rl-fork" data-op="target" data-id="${detail.feature.id}">
    <div class="rl-wrap"><label>子系统节点<select name="revision">${detail.revisions.map(r=>`<option ${r===detail.pending?"selected":""}>${e(r)}</option>`).join("")}</select></label>
      <label>特性预计转测日期<input name="time" type="date"></label></div>
    ${returns}${footer("添加合入目标")}</form>`;
  return `<form class="rl-fork" data-op="fork"${convert ? ` data-convert="${current.id}"` : ""}>
    ${source}
    <div class="rl-wrap">
      <label>特性版本号<input name="version" maxlength="160" required pattern=".*\\S.*" placeholder="例如 B-F01"
        ${convert ? `value="${e(current.version)}" readonly` : ""}></label>
      <label>特性预计转测日期<input type="date" name="time"
        ${convert ? `${dateAttrs(e,current.test_plan)} readonly` : ""}></label>
    </div>
    <label>特性名称<input name="name" maxlength="160" placeholder="可选，默认与版本号一致"></label>
    <div class="rl-wrap"><label>子系统<input name="subsystem" maxlength="160" placeholder="例如 日志服务"></label>
      <label>分支名<input name="branch" maxlength="160" placeholder="例如 feature/log-sync"></label></div>
    ${returns}
    ${convert ? `<p>确认后，${e(current.trunk)} · ${e(current.version)} 将移出主干，保留为特性分支，转测日期不变。</p>` : ""}
    ${footer(convert ? "确认转为特性" : "确认拉出")}
  </form>`;
}

export function presetForm(e, trunk, existing, features, catalog) {
  const picker = catalog && !existing && catalog.trunks.length;
  const branch = catalog?.trunks.find(t=>t.code===trunk);
  const chosen = branch?.code || (catalog?.trunks.length===1 ? catalog.trunks[0].code : "");
  return `<form class="rl-preset" data-op="preset" data-day="${e(catalog?.day || "")}">
    ${picker ? `<div class="rl-picker">
      <label>主干名称<select data-plan-trunk aria-label="主干名称">
        <option value="">选择主干</option>
        ${catalog.trunks.map(t=>`<option value="${e(t.code)}" ${t.code===chosen ? "selected" : ""}>${e(branchLabel(t))}</option>`).join("")}
      </select></label>
      <div>版本号<details class="rl-choices">
        <summary aria-label="选择版本号"><span>选择版本号</span></summary>
        <div class="rl-menu">
          <input type="search" aria-label="搜索版本号" placeholder="搜索版本号或节点编码">
          <div class="rl-checks"></div>
          <button type="button" class="rl-link" data-done>完成</button>
        </div>
      </details></div>
      <button type="button" data-add-main ${chosen ? "" : "disabled"}>＋ 新建主干版本</button>
    </div>` : ""}
    <div class="rl-entry rl-head"><span>${existing ? e(branch ? branchLabel(branch) : trunk) : "主干 / 特性"}</span><span>版本号</span><span>预计转测日期</span></div>
    <div class="rl-groups">${picker ? "" : group(e,existing,features,
      !existing && catalog?.day ? {time:catalog.day} : null)}</div>
    <div class="rl-row">
      ${existing ? "<small>已有关联将保留</small>" : picker
        ? `<small class="rl-selection" aria-live="polite"></small>`
        : '<button type="button" class="rl-link" data-add-main>＋ 添加主干</button>'}
      <div class="rl-wrap"><button type="button" data-close>取消</button>
      <button type="submit" class="rl-primary" ${picker ? "disabled" : ""}>保存排期</button></div>
    </div>
  </form>`;
}

// Each checked package owns its own draft and child rows. Switching branches
// changes only the list of candidates, never the already selected packages.
export function bindPicker(form, e, catalog) {
  const trunk = form.querySelector("[data-plan-trunk]");
  if (!trunk) return;
  const menu = form.querySelector(".rl-choices");
  const search = menu.querySelector("input");
  const list = menu.querySelector(".rl-checks");
  const groups = form.querySelector(".rl-groups");
  const add = form.querySelector("[data-add-main]");
  const submit = form.querySelector('[type="submit"]');
  const {day} = form.dataset;
  const versions = new Map(catalog.versions.map(n=>[String(n.id),n]));
  const selection = () => ({
    trunk: trunk.value, label: branchLabel(catalog.trunks.find(t=>t.code===trunk.value)),
    time: day || ""
  });

  function update() {
    const count = groups.childElementCount;
    const checked = list.querySelectorAll("input:checked").length;
    menu.querySelector("summary span").textContent = !trunk.value ? "请先选择主干" :
      checked ? `已勾选 ${checked} 个版本` : "选择版本号";
    form.querySelector(".rl-selection").textContent =
      (day ? `新版本日期 · ${day}　` : "") + `已选 ${count} 个主干版本`;
    submit.disabled = !count;
    add.disabled = !trunk.value;
  }

  function populate() {
    search.value = "";
    const selected = new Set([...groups.querySelectorAll("[data-node-id]")].map(n=>n.dataset.nodeId));
    list.innerHTML = catalog.versions.filter(n=>n.trunk===trunk.value).map(n=>
      `<label><input type="checkbox" value="${n.id}" ${selected.has(String(n.id))?"checked":""}>
        <b>${e(n.version)}</b><small>${e(n.code)}</small><time>${e(n.test_plan?.slice(0,10) || "待排期")}</time></label>`
    ).join("") + '<small class="rl-no-match">暂无匹配版本</small>';
    update();
  }

  populate();
  trunk.addEventListener("change", () => { menu.open=false; populate(); });
  menu.querySelector("summary").addEventListener("click", ev => {
    if (!trunk.value) { ev.preventDefault(); trunk.focus(); }
  });
  menu.addEventListener("toggle", () => {
    if (menu.open) { populate(); search.focus(); }
  });
  menu.addEventListener("keydown", ev => {
    if (ev.key==="Enter" && ev.target===search) ev.preventDefault();
    if (ev.key==="Escape") {
      ev.preventDefault();
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  });
  menu.querySelector("[data-done]").addEventListener("click", () => {
    menu.open=false;
    menu.querySelector("summary").focus();
  });
  menu.addEventListener("focusout", ev => {
    if (ev.relatedTarget && !menu.contains(ev.relatedTarget)) menu.open=false;
  });
  form.addEventListener("pointerdown", ev => { if (!menu.contains(ev.target)) menu.open=false; });
  search.addEventListener("input", () => {
    const q = search.value.trim().toLowerCase();
    for (const row of list.querySelectorAll("label")) row.hidden = !row.textContent.toLowerCase().includes(q);
  });
  list.addEventListener("change", ev => {
    const id = ev.target.value;
    const n = versions.get(id);
    if (ev.target.checked) {
      groups.insertAdjacentHTML("beforeend",group(e,n,[],selection()));
    } else {
      groups.querySelector(`[data-node-id="${id}"]`)?.closest(".rl-group")?.remove();
    }
    update();
  });
  add.addEventListener("click", ev => {
    ev.stopPropagation();
    menu.open=false;
    groups.insertAdjacentHTML("beforeend",group(e,null,[],selection()));
    update();
    groups.lastElementChild.querySelector("[data-version]").focus();
  });
  groups.addEventListener("click", ev => {
    const row = ev.target.closest('[data-level="main"]');
    if (!row || !ev.target.closest("[data-remove]")) return;
    ev.stopPropagation();
    const id = row.querySelector("[data-version]").dataset.nodeId;
    const check = id && list.querySelector(`input[value="${id}"]`);
    if (check) check.checked=false;
    row.closest(".rl-group").remove();
    update();
  });
}

export function changeRows(button, e) {
  const parent = button.closest(".rl-group");
  const day = button.form.dataset.day;
  const selection = day ? {time:day} : null;
  if (button.hasAttribute("data-remove")) {
    const row = button.closest(".rl-entry");
    (row.dataset.level === "main" ? parent : row).remove();
  } else if (parent) {
    button.insertAdjacentHTML("beforebegin",versionRow(true,e,null,selection));
    button.previousElementSibling.querySelector("[data-version]").focus();
  } else {
    const groups = button.form.querySelector(".rl-groups");
    groups.insertAdjacentHTML("beforeend",group(e,null,[],selection));
    groups.lastElementChild.querySelector("[data-version]").focus();
  }
}

export function presetRows(form, trunk) {
  return [...form.querySelectorAll("[data-level]")].map(row => {
    const feature = row.dataset.level === "feature";
    const input = row.querySelector("[data-version]");
    const code = input.dataset.code || (!feature && trunk);
    const version = input.value.trim();
    const result = {feature, version:code ? code+" / "+version : version, time:datePayload(row.querySelector("[data-time]"))};
    if (input.dataset.nodeId) result.node_id = Number(input.dataset.nodeId);
    return result;
  });
}

export function importPanel(kind) {
  const tickets = kind === "tickets";
  const help = tickets ? `<p>填入特性版本号和工单号。同一行的 SR 和问题单会自动关联。</p>
    <div class="rl-sample"><table>
      <thead><tr><th>特性版本号</th><th>SR 编号</th><th>问题单号</th></tr></thead>
      <tbody><tr><td>V1.1-F01</td><td>SR-001</td><td>DI-001</td></tr>
      <tr><td>V1.1-F01</td><td>SR-001</td><td>DI-002</td></tr></tbody>
    </table></div>
    <small>SR 和问题单可只填一项。特性对应多个包时补填主干版本号，描述和标题可选。</small>`
    : `<p>主干顶格写。特性用 Excel「增加缩进」，或在版本号前加空格。</p>
    <div class="rl-sample"><table>
      <thead><tr><th>版本号</th><th>转测时间</th></tr></thead>
      <tbody><tr><td>V1.1</td><td>2027-01-15</td></tr>
      <tr><td class="rl-indent">V1.1-F01</td><td>2027-01-10</td></tr>
      <tr><td class="rl-indent">V1.1-F02</td><td>2027-01-12</td></tr>
      <tr><td>V1.2</td><td>2027-01-29</td></tr></tbody>
    </table></div>
    <small>每个特性归到上方最近的主干。旧版三列、四列和六表明细仍可导入。</small>`;
  return `${help}
    ${tickets?"":"<p>回填实际合入可用「版本明细模板」的「合入与随包关系」表，填写原特性编号、子系统节点、目标主干、目标节点和实际合入时间。</p>"}
    <footer class="rl-row"><div class="rl-wrap"><button data-kind="${kind}" data-download="0">下载模板</button>
      <button data-kind="${kind}" data-download="1">下载示例</button>
      ${tickets?"":'<button data-kind="details" data-download="0">版本明细模板</button>'}</div>
      <input type="file" data-kind="${kind}" accept=".xlsx" hidden>
      <button class="rl-primary" data-choose>选择文件并预览</button></footer>
    <small>支持 .xlsx 文件，最大 8 MB</small>`;
}
