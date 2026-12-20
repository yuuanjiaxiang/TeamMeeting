// The sidebar already selects the organization. A trunk selection only affects
// the current organization and can never select another organization's nodes.
export function trunkButton(team, writable, e) {
  if (!team) return "";
  const title = e(team);
  return `<div class="rl-local" title="当前团队 · ${title}">
    <strong>${title}</strong>${writable ? '<button data-trunks>主干设置</button>' : ""}
  </div>`;
}

export function trunkSettings(data,e) {
  const {parent,available,trunks} = data;
  const local = new Map(trunks.map(t=>[t.code,t]));
  const title = t => e(t.name===t.code ? t.code : t.code+" · "+t.name);
  const options = available.map(t=>{
    const current = local.get(t.code);
    const checked = current?.inherit_from===parent.id;
    return `<label><input name="codes" type="checkbox" value="${e(t.code)}" ${checked?"checked":""}>
      <span>${title(t)}</span>${current&&!checked?"<small>保留本地排期</small>":""}</label>`;
  }).join("");
  const source = parent ? `<form data-op="inherit" data-parent="${parent.id}">
    <h3>继承上级主干 · ${e(parent.name)}</h3>
    ${options ? `<small>勾选后自动同步主干版本、计划出包和预计转测。自己改过的字段会保留。</small>
      <div class="rl-inherit-list">${options}</div>
      <footer class="rl-row"><small>取消勾选会停止同步，保留已有版本。</small>
        <button type="submit" class="rl-primary">保存继承设置</button></footer>`
      : "<small>上级还没有主干，可先在本团队新建。</small>"}
    </form>` : "";
  return `<section class="rl-trunks"><h3>本团队主干 · ${trunks.length}</h3>
    <div class="rl-trunk-list">${trunks.map(t=>`<span>${title(t)} <b>${t.inherit_from?"跟随上级":"独立"}</b></span>`).join("")
      || "<small>暂无主干</small>"}</div>
    <form data-op="trunk"><h3>新建本地主干</h3>
      <div class="rl-wrap"><label>主干编码<input name="code" maxlength="160" required placeholder="例如 MO-Main" pattern=".*\\S.*"></label>
        <label>显示名称（选填）<input name="name" maxlength="160" placeholder="例如 组网主干"></label>
        <button type="submit">新建主干</button></div></form>
    ${source}</section>`;
}

export function planSource(trunks,node) {
  if (!node.test_plan || !trunks?.some(t=>t.code===node.trunk && t.inherit_from)) return "";
  return node.follow_test_plan ? "跟随上级" : "本地排期";
}
