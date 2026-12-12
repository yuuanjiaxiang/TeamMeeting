import {maps,kinds,isoToday,mapContent,empty} from "./atlas-render.js";
import {entryEditor,grantPanel} from "./atlas-forms.js";

const endpoint="/api/team-maps";
export function createTeamMaps({root,api,context,toast,escapeHtml:e}) {
  const content=root.querySelector("[data-tm-content]"), dialog=root.querySelector("dialog"), body=dialog.querySelector("[data-tm-dialog-body]");
  const defaults=()=>({key:"business",scope:"tree",member:0,month:isoToday().slice(0,7),kind:"all",axis:0,role:0,fromRole:0,roleQuery:"",fold:new Set()});
  content.addEventListener("input",event=>{
    const filter=event.target.closest(".at-filter");
    if(!filter)return;
    const query=filter.querySelector("input").value.trim().toLowerCase();
    const mode=filter.querySelector("select").value;
    const cards=content.querySelectorAll(".at-goal");
    for(const card of cards)card.hidden=Boolean(mode && mode!==card.dataset.mode)||!card.textContent.toLowerCase().includes(query);
    content.querySelector("[data-no-goals]").hidden=Array.from(cards).some(card=>!card.hidden);
  });
  let s=defaults(), d=null, who="", sequence=0, dialogSeq=0;
  const write=(path,method,data)=>api(endpoint+path+"?scope="+s.scope,{method,body:JSON.stringify(data)});
  const valid=(ctx,n)=>Boolean(ctx && ctx===context() && n===sequence);
  function close(){dialogSeq++;if(dialog.open)dialog.close();body.replaceChildren();}
  function leave(){sequence++;who="";d=null;s=defaults();close();content.replaceChildren();}
  function show(title,html){close();dialog.querySelector("h2").textContent=title;body.innerHTML=html;dialog.showModal();}
  const error=err=>e(err.message||"暂时无法加载");
  function display() {
    if(!d)return;
    const names={business:"目标拆解 · 人岗匹配",organization:"岗位结构 · 后备梯队",talent:"关键事项 · 沟通跟进",climate:"团队活动 · 认可与回顾"};
    content.dataset.map=s.key;
    const visible=Object.keys(maps).filter(k=>Object.values(d.maps[k]).some(ids=>ids.length));
    content.innerHTML=`<section class="at-shell"><header class="at-heading"><div><small>${e(d.orgs.find(o=>o.id===d.selected)?.path||"当前团队")}</small><h2>管理地图</h2></div>
      <div class="at-controls"><label>组织范围<select data-filter="scope"><option value="tree" ${s.scope==="tree"?"selected":""}>本层及下级</option><option value="self" ${s.scope==="self"?"selected":""}>仅本层</option></select></label>
      ${d.root?'<button type="button" class="at-action" data-grants>授权白名单</button>':""}</div></header>
      <nav class="at-map-tabs" aria-label="四张地图">${visible.map(k=>`<button type="button" data-map="${k}" aria-pressed="${s.key===k}"><strong>${maps[k]}</strong><small>${names[k]}</small></button>`).join("")}</nav>
      ${visible.includes(s.key)&&d.entries?mapContent(s.key,d,s,e):empty("当前范围没有已授权的地图")}</section>`;
  }
  async function load(){
    const ctx=context(); if(!ctx){leave();return;}
    if(who!==ctx){leave();who=ctx;}
    const n=++sequence;close();d=null;content.innerHTML='<p class="at-empty" role="status">正在读取地图…</p>';
    try{
      const meta=await api(endpoint+"?scope="+s.scope);if(!valid(ctx,n))return;
      if(!meta.maps || !Array.isArray(meta.orgs))throw new Error("该服务仍在运行旧版四张地图，请打开新版灰度服务");
      const visible=Object.keys(maps).filter(k=>Object.values(meta.maps[k]).some(ids=>ids.length));
      if(!visible.includes(s.key))s.key=visible[0]||"";
      if(!s.key){d=meta;display();return;}
      const params=new URLSearchParams({scope:s.scope});
      if(s.key==="climate")params.set("month",s.month);
      if(s.key==="talent"&&s.member)params.set("member",s.member);
      const result=await api(endpoint+"/"+s.key+"?"+params);if(!valid(ctx,n))return;
      d=result;if(s.key==="talent")s.member=d.member;display();
    }catch(err){if(valid(ctx,n)){d=null;content.innerHTML=`<p class="at-empty" role="alert">${error(err)} <button type="button" class="at-minor" data-reload>重新加载</button></p>`;}}
  }
  async function editor(kind,record,seed={}) {
    if(!d)return;
    const ctx=who,n=sequence;
    show((record?"编辑":"新增")+kinds[kind],'<form data-entry-form><div data-fields></div><footer><p class="at-error" role="alert"></p><button type="button" class="at-minor" data-close>取消</button><button type="submit">保存</button></footer></form>');
    const form=body.querySelector("form"), bottom=form.lastElementChild;
    let values;
    try{values=entryEditor({d,key:s.key,kind,record,seed,form,e});form.append(bottom);}
    catch(err){close();toast(err.message);return;}
    const ticket=dialogSeq;
    form.onsubmit=async ev=>{
      ev.preventDefault();if(!valid(ctx,n)||ticket!==dialogSeq)return;
      const btn=form.querySelector("[type=submit]");btn.disabled=true;
      try{const result=await write("/entries"+(record?"/"+record.id:""),record?"PATCH":"POST",values());
        if(valid(ctx,n)&&ticket===dialogSeq){if(kind==="role")s.role=result.id;close();await load();toast("已保存");}}
      catch(err){if(valid(ctx,n)&&ticket===dialogSeq){form.querySelector(".at-error").textContent=err.message;btn.disabled=false;}}
    };
  }
  async function history(id) {
    const ctx=who,n=sequence,ticket=++dialogSeq;
    try{const result=await api(endpoint+"/entries/"+id+"/history?scope="+s.scope);
      if(!valid(ctx,n)||ticket!==dialogSeq)return;
      show("修订记录",result.versions.map(r=>`<article class="at-version"><small>版本 ${r.version} · ${e(r.updated_at.replace("T"," "))}</small><h4>${e(r.title||kinds[r.kind])}</h4>
        ${[r.note,r.next_action,r.outcome,r.plan,r.measure,r.evidence,r.output,r.levels?.join(" / "),r.requirements?.join(" / "),r.unit?String(r.current)+" / "+r.target+" "+r.unit:""].filter(Boolean).map(t=>`<p>${e(t)}</p>`).join("")}</article>`).join(""));
    }catch(err){if(valid(ctx,n)&&ticket===dialogSeq)toast(err.message);}
  }
  async function grants(){
    const ctx=who,n=sequence,ticket=++dialogSeq;
    try{
      const out=await api(endpoint+"/grants");if(!valid(ctx,n)||ticket!==dialogSeq)return;
      show("授权白名单",grantPanel(out,e)); const token=dialogSeq, form=body.querySelector("form");
      const active=()=>valid(ctx,n)&&dialogSeq===token;
      const err=msg=>{if(active())form.querySelector(".at-error").textContent=msg;};
      form.onsubmit=async ev=>{
        ev.preventDefault();if(!active())return;const btn=form.querySelector("button[type=submit]");btn.disabled=true;
        const p=Object.fromEntries(new FormData(form));p.user_id=Number(p.user_id);p.org_id=Number(p.org_id);p.subtree=Boolean(Number(p.subtree));
        p.version=out.grants.find(g=>g.user_id===p.user_id&&g.org_id===p.org_id&&g.map_key===p.map_key)?.version||0;
        try{await write("/grants","POST",p);if(active()){toast("授权已保存");await grants();}}catch(ex){err(ex.message);btn.disabled=false;}
      };
      body.querySelectorAll("[data-change-grant]").forEach(b=>b.onclick=()=>{const g=out.grants.find(g=>g.id===Number(b.dataset.changeGrant));
        for(const k of ["user_id","org_id","map_key","mode","subtree"])form.elements[k].value=String(g[k]);form.elements.mode.focus();});
      body.querySelectorAll("[data-revoke]").forEach(b=>b.onclick=async()=>{const g=out.grants.find(g=>g.id===Number(b.dataset.revoke));
        if(!active()||!window.confirm("撤销这条账号授权？此后的请求将按剩余授权重新判断。"))return;b.disabled=true;
        try{await write("/grants/"+g.id,"DELETE",{version:g.version});if(active()){toast("授权已撤销");await grants();}}catch(ex){err(ex.message);b.disabled=false;}});
    }catch(err){if(valid(ctx,n)&&ticket===dialogSeq)toast(err.message);}
  }
  root.addEventListener("click",ev=>{
    const b=ev.target.closest("button");if(!b)return;
    if(b.hasAttribute("data-tm-close")||b.hasAttribute("data-close")){close();return;}
    const t=b.dataset;
    if("reload" in t){s.member=0;load();return;}
    if(!d||who!==context())return;
    if(t.map){s.key=t.map;s.fromRole=0;load();}
    else if(t.person){s.fromRole=s.key==="organization"?(Number(b.closest("[data-origin-role]")?.dataset.originRole)||s.role):0;s.key="talent";s.member=Number(t.person);s.kind="all";load();content.scrollIntoView({block:"start"});}
    else if("backRole" in t){s.key="organization";s.role=s.fromRole;s.fromRole=0;load();}
    else if(t.role){s.role=Number(t.role);display();}
    else if(t.fold){const id=Number(t.fold);if(s.fold.has(id))s.fold.delete(id);else s.fold.add(id);display();}
    else if(t.filterKind){s.kind=t.filterKind;display();}
    else if(t.add){const parent=d.entries.find(r=>r.id===Number(t.parent||t.goal));editor(t.add,null,{parent_role_id:Number(t.parent)||null,goal_id:Number(t.goal)||null,org_id:parent?.org_id});}
    else if(t.edit){const r=d.entries.find(r=>r.id===Number(t.edit));if(r)editor(r.kind,r);}
    else if(t.history)history(Number(t.history));else if("grants" in t)grants();
  });
  root.addEventListener("change",ev=>{const f=ev.target.dataset.filter;if(!f||who!==context())return;
    if(f==="axis"){s.axis=Number(ev.target.value);display();return;}
    if(f==="scope"){s.scope=ev.target.value;s.member=0;s.role=0;s.fromRole=0;}
    if(f==="month"){if(!ev.target.value)return;s.month=ev.target.value;}
    if(f==="member"){s.member=Number(ev.target.value);s.kind="all";s.fromRole=0;}load();
  });
  function roleSearch(ev){
    const el=ev.target;if(!el.hasAttribute("data-role-search")||ev.isComposing||!d||who!==context())return;
    s.roleQuery=el.value;const pos=el.selectionStart;display();const next=content.querySelector("[data-role-search]");
    next.focus({preventScroll:true});next.setSelectionRange(pos,pos);
  }
  root.addEventListener("input",roleSearch);root.addEventListener("compositionend",roleSearch);
  dialog.addEventListener("cancel",()=>{dialogSeq++;body.replaceChildren();});
  document.addEventListener("visibilitychange",()=>{if(!document.hidden&&context()&&!dialog.open)load();});
  return {load,leave};
}
