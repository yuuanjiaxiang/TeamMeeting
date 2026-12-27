const path="/api/module-admins";
const names={releases:"版本管理",meetings:"会议管理"};

export function bindDelegation({api, escapeHtml:e, currentTeam, canGrant, invalidate, toast}) {
  const dialog=document.getElementById("delegationDialog");
  const open=document.getElementById("openDelegation");
  if (!dialog || !open) return;
  let request=0, data=null;
  const $=selector=>dialog.querySelector(selector);

  const account=u=>e(u.display_name)+" · "+e(u.username);
  function users(term="") {
    const keyword=term.trim().toLowerCase();
    const shown=data.users.filter(u=>(u.display_name+" "+u.username).toLowerCase().includes(keyword));
    $("[name=user_id]").innerHTML='<option value="">'+(shown.length?"选择普通账号":"未找到账号")+'</option>'+
      shown.map(u=>`<option value="${u.id}">${account(u)}（${e(data.orgs[u.org_unit_id])}）</option>`).join("");
  }

  function draw(org) {
    const list=data.grants.filter(g=>g.org_id===org);
    $("[data-grants]").innerHTML=list.length ? list.map(g=>`<div class="delegate-line">
      <span>${account(g)}</span><strong>${names[g.module_key]}</strong>
      <button type="button" class="secondary" data-revoke="${g.id}">撤销</button></div>`).join("") :
      "<p>本团队还没有模块管理员。</p>";
    const sync=data.integrations?.find(t=>t.org_id===org);
    $("[data-star]").innerHTML=sync ? `<div class="delegate-line"><strong>${e(sync.mode)} · ${sync.enabled?"已启用":"未授权"}</strong>
        ${sync.mode==="OAuth" ? `<button type="button" class="secondary" data-sync="${org}">${sync.enabled?"停用任务":"授权同步"}</button>` : ""}</div>
      <p>${e(sync.subSystem)} · PBI ${e(sync.pbiId)} · 每 ${sync.intervalMinutes} 分钟 · 每页 ${sync.pageSize} 条 · 超时 ${sync.timeoutSeconds} 秒</p>
      <p>最近成功　${e(sync.last_success?.replace("T"," ") || "暂无记录")}</p>
      ${sync.error?`<p role="alert">${e(sync.error)}</p>`:""}` :
      "<p>本团队暂无 STAR 任务。请在内网服务器配置查询范围和 OAuth 凭据，再由根管理员启用。</p>";
  }

  async function load(org) {
    const seq=++request;
    const result=await api(path);
    if (request!==seq || !canGrant()) return;
    data=result;
    dialog.innerHTML=`<header class="delegate-line"><h2 id="delegationTitle">管理授权</h2>
      <button class="secondary" type="button" data-close>关闭</button></header>
      <label>授权团队<select name="org_id">${Object.entries(data.orgs).map(([id,title])=>
        `<option value="${id}" ${+id===org?"selected":""}>${e(title)}</option>`).join("")}</select></label>
      <h3>模块管理员</h3><p>仅增加当前所选团队的模块权限，不含下级团队。原用户类型和四张地图白名单保持不变。</p>
      <form><input type="search" placeholder="搜索姓名或账号" aria-label="搜索姓名或账号">
        <select name="user_id" required aria-label="授权账号"></select>
        <select name="module_key" aria-label="管理模块"><option value="releases">版本管理</option>
          <option value="meetings">会议管理</option></select><button>添加授权</button></form>
      <div data-grants></div><h3>STAR 特性与需求同步</h3><div data-star></div>
      <div role="alert" data-error></div>`;
    users();
    draw(+$("[name=org_id]").value);
    if (!dialog.open) dialog.showModal();
  }
  function error(err) {
    if (err.name==="AbortError" || !canGrant()) return;
    if (dialog.open) $("[data-error]").textContent=err.message;
    else toast(err.message);
  }
  async function change(url,method,payload) {
    const org=+$("[name=org_id]").value;
    if (!canGrant() || !dialog.open || dialog.dataset.busy) return;
    dialog.dataset.busy="1";
    try {
      await api(url,{method,body:payload?JSON.stringify(payload):undefined});
      invalidate();
      if (dialog.open) await load(org);
      toast("授权设置已更新");
    } finally { delete dialog.dataset.busy; }
  }

  open.addEventListener("click",()=>load(currentTeam()).catch(error));
  dialog.addEventListener("close",()=>{ request++; data=null; dialog.replaceChildren(); });
  dialog.addEventListener("input",ev=>{ if (ev.target.type==="search") users(ev.target.value); });
  dialog.addEventListener("change",ev=>{ if (ev.target.name==="org_id") draw(+ev.target.value); });
  dialog.addEventListener("submit",ev=>{
    ev.preventDefault();
    const f=ev.target.elements;
    change(path,"POST",{org_id:+$("[name=org_id]").value,user_id:+f.user_id.value,module_key:f.module_key.value}).catch(error);
  });
  dialog.addEventListener("click",ev=>{
    const d=ev.target.closest("button")?.dataset;
    if (!d) return;
    if ("close" in d) return dialog.close();
    if (d.revoke) {
      const g=data.grants.find(r=>r.id===+d.revoke);
      if (confirm(`撤销 ${g.display_name} 在 ${data.orgs[g.org_id]} 的${names[g.module_key]}权限？`))
        change(path+"/"+g.id,"DELETE").catch(error);
    }
    if (d.sync) {
      const t=data.integrations.find(r=>r.org_id===+d.sync);
      if (confirm(`${t.enabled?"停用":"授权"} ${data.orgs[t.org_id]} 的 STAR 只读同步？\nPBI ${t.pbiId} · ${t.subSystem}`))
        change(path+"/star","POST",{org_id:t.org_id,revision:t.revision,enabled:!t.enabled}).catch(error);
    }
  });
}
