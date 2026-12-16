// Both direct entry and the two-column worksheet describe a sequence of
// packages, each followed by zero or more feature versions.
function versionRow(feature, e, existing) {
  const type = feature ? "特性" : "主干";
  const version = feature ? existing?.revision : existing?.version;
  const time = feature ? existing?.feature_test_plan : existing?.test_plan;
  const code = feature ? existing?.code : existing?.trunk;
  return `<div class="rl-entry ${feature ? "rl-child" : ""}" data-level="${feature ? "feature" : "main"}">
    <span>${type}</span>
    <input type="text" data-version aria-label="${type}版本号" maxlength="160" required pattern=".*\\S.*"
      placeholder="${feature ? "V1.1-F01" : "V1.1"}" value="${e(version || "")}"
      ${existing ? `readonly data-code="${e(code)}" title="${e(code)}"` : ""}>
    <input type="datetime-local" data-time aria-label="${type}转测时间" required
      value="${e(time?.replace(" ","T") || "")}">
    ${existing ? "" : `<button type="button" aria-label="移除${type}行" title="移除${type}行" data-remove>×</button>`}
  </div>`;
}

function group(e, existing, features=[]) {
  return `<section class="rl-group">
    ${versionRow(false,e,existing)}
    ${features.map(f=>versionRow(true,e,f)).join("")}
    <button type="button" class="rl-link" data-add-feature>＋ 添加特性</button>
  </section>`;
}

export function presetForm(e, trunk, existing, features) {
  return `<form class="rl-preset" data-op="preset">
    <p>${existing ? "修改预计转测时间，或为当前主干追加特性。" : "先填主干版本，再在下方添加特性。各版本可分别设置转测时间。"}
    ${trunk ? `<b class="rl-tag">${e(trunk)}</b>` : ""}</p>
    <div class="rl-entry rl-head"><span>层级</span><span>版本号</span><span>预计转测时间</span></div>
    <div class="rl-groups">${group(e,existing,features)}</div>
    <div class="rl-row">
      ${existing ? "<small>已有关联将保留</small>" : '<button type="button" class="rl-link" data-add-main>＋ 添加主干</button>'}
      <div class="rl-wrap"><button type="button" data-close>取消</button>
      <button type="submit" class="rl-primary">保存排期</button></div>
    </div>
  </form>`;
}

export function changeRows(button, e) {
  const parent = button.closest(".rl-group");
  if (button.hasAttribute("data-remove")) {
    const row = button.closest(".rl-entry");
    (row.dataset.level === "main" ? parent : row).remove();
  } else if (parent) {
    button.insertAdjacentHTML("beforebegin",versionRow(true,e));
    button.previousElementSibling.querySelector("[data-version]").focus();
  } else {
    const groups = button.form.querySelector(".rl-groups");
    groups.insertAdjacentHTML("beforeend",group(e));
    groups.lastElementChild.querySelector("[data-version]").focus();
  }
}

export function presetRows(form, trunk) {
  return [...form.querySelectorAll("[data-level]")].map(row => {
    const feature = row.dataset.level === "feature";
    const input = row.querySelector("[data-version]");
    const code = input.dataset.code || (!feature && trunk);
    const version = input.value.trim();
    return {feature, version:code ? code+" / "+version : version, time:row.querySelector("[data-time]").value};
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
      <tbody><tr><td>V1.1</td><td>2027-01-15 09:00</td></tr>
      <tr><td class="rl-indent">V1.1-F01</td><td>2027-01-10 14:00</td></tr>
      <tr><td class="rl-indent">V1.1-F02</td><td>2027-01-12 10:00</td></tr>
      <tr><td>V1.2</td><td>2027-01-29 09:00</td></tr></tbody>
    </table></div>
    <small>每个特性归到上方最近的主干。旧版三列、四列和六表明细仍可导入。</small>`;
  return `${help}
    <footer class="rl-row"><div class="rl-wrap"><button data-kind="${kind}" data-download="0">下载模板</button>
      <button data-kind="${kind}" data-download="1">下载示例</button></div>
      <input type="file" data-kind="${kind}" accept=".xlsx" hidden>
      <button class="rl-primary" data-choose>选择文件并预览</button></footer>
    <small>支持 .xlsx 文件，最大 8 MB</small>`;
}
