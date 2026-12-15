import {isoToday,kinds,maps} from "./atlas-render.js";

const spec={
  goal:"member_id title goal_id day due baseline current target unit measure stage criteria update_note", project:"title goal_id role_id member_id day due state output",
  role:"title parent_role_id member_id backup mentor readiness requirements plan day review",
  milestone:"title note outcome day",follow:"title note next_action review visibility day",assessment:"day role_id levels evidence",
  activity:"title day note",reflection:"day note"
};
const labels={stage:"当前阶段",criteria:"验收标准",update_note:"里程碑与进展",org_id:"所属团队",title:"名称",member_id:"负责人",day:"日期",due:"截止日期",unit:"指标单位",baseline:"基线值",current:"当前值",target:"目标值",measure:"衡量口径",goal_id:"所属目标",role_id:"关联岗位",parent_role_id:"上级岗位",backup:"后备员工",mentor:"导师",readiness:"后备准备度",requirements:"岗位能力要求",plan:"发展计划",review:"下次复核",note:"内容",outcome:"结果 / 影响",next_action:"约定的下一步",visibility:"可见范围",levels:"本次评估",evidence:"评估依据",state:"项目状态",output:"交付物"};
const lists={stage:["计划中","进行中","受阻","待验收","已验收"],state:["计划中","进行中","已完成","受阻"],readiness:["待培养","培养中","可接任"],visibility:["仅记录人","授权范围内"]};
const numeric=new Set(["org_id","member_id","goal_id","role_id","parent_role_id","mentor","backup","target","current","baseline"]);
const long=new Set(["criteria","update_note","measure","output","plan","note","outcome","next_action","evidence"]);

export function entryEditor({d,key,kind,record,seed,form,e}) {
  const fields=spec[kind].split(" "), people=d.people, available=new Set(d.maps[key].edit);
  const isTalent=key==="talent";
  if (isTalent && ["milestone","follow"].includes(kind) && d.member===d.own_member) d.maps.talent.self.forEach(id=>available.add(id));
  const person=people.find(p=>p.id===d.member);
  const org=d.orgs.find(o=>o.id===d.selected);
  if(!org || !available.has(org.id) || (isTalent && person?.org_id!==org.id) || (record && record.org_id!==org.id))
    throw new Error("当前团队不可编辑");
  const esc=v=>e(String(v??""));
  const opt=(v,t,selected)=>`<option value="${esc(v)}" ${String(v)===String(selected)?"selected":""}>${esc(t)}</option>`;
  const roleRows=(d.roles||[]).concat((d.related||[]).filter(r=>r.kind==="role"),d.entries.filter(r=>r.kind==="role"));
  const goals=d.entries.filter(r=>r.kind==="goal");
  const upper=d.references||[];
  const v={...seed,...record};
  const renderSelect=(field,value)=>{
    const employee=["member_id","backup","mentor"].includes(field);
    const refKind=field==="goal_id"?"goal":"role";
    const local=employee?people:field==="goal_id"?(kind==="goal"?[]:goals):roleRows;
    const rows=local.filter(r=>r.org_id===org.id && (employee || r.id!==record?.id));
    const refs=employee?[]:upper.filter(r=>r.kind===refKind);
    const group=(name,options)=>options?`<optgroup label="${name}">${options}</optgroup>`:"";
    const localOptions=rows.map(r=>opt(r.id,employee?r.name:r.title,value)).join("");
    let html=opt("",field==="parent_role_id"?"无（本层顶级岗位）":"未指定",value);
    html+=refs.length?group("本层",localOptions):localOptions;
    html+=group("上层",refs.map(r=>opt(r.id,r.team+" · "+r.title,value)).join(""));
    if(record && value && ![...rows,...refs].some(x=>x.id===value))html+=opt(value,"保留已有的关联",value);
    return html;
  };
  function input(name) {
    let val=v[name]??(name==="day"?isoToday():""), label=name==="member_id" && kind==="role"?"在岗员工":labels[name];
    if(kind==="goal" && name==="goal_id"){
      if(!val && !upper.some(r=>r.kind==="goal"))return "";
      label="关联上层目标（可选）";
    }
    if(name==="levels"||name==="requirements") return `<fieldset class="at-ratings"><legend>${label}</legend>${d.axes.map((a,i)=>`<label>${a}<select name="${name}-${i}" required>${opt("","请选择",val[i])}${[1,2,3,4,5].map(n=>opt(n,n+" 级",val[i])).join("")}</select></label>`).join("")}</fieldset>`;
    let field;
    if(long.has(name))field=`<textarea name="${name}" maxlength="1200" rows="3" ${["note","evidence","criteria"].includes(name)?"required":""}>${esc(val)}</textarea>`;
    else if(lists[name])field=`<select name="${name}">${lists[name].map(o=>opt(o,o,val)).join("")}</select>`;
    else if(["day","due","review"].includes(name)) field=`<input name="${name}" type="date" value="${esc(val)}" ${name!=="review"?"required":""}>`;
    else if(["baseline","current","target"].includes(name))field=`<input type="number" step="any" required name="${name}" value="${esc(val)}">`;
    else if(numeric.has(name))field=`<select name="${name}">${renderSelect(name,val)}</select>`;
    else field=`<input name="${name}" maxlength="100" required value="${esc(val)}">`;
    return `<label class="${long.has(name)?"at-wide":""}">${label}${field}</label>`;
  }
  form.innerHTML=`<div class="at-fields"><label>所属团队<input value="${esc(org.path)}" readonly></label>${fields.map(input).join("")}</div>`;
  if(kind==="goal"){
    form.querySelector(".at-fields").insertAdjacentHTML("afterbegin",
      `<div class="at-mode at-wide">${["量化目标","定性目标"].map((mode,i)=>
        `<label><input type="radio" name="mode" value="${mode}" ${(v.mode||"量化目标")===mode?"checked":""}><span><b>${mode}</b><small>${i?"按阶段和验收标准跟进":"按基线和数值跟进"}</small></span></label>`).join("")}</div>`);
    form.elements.criteria.placeholder="例如：值班人员可独立完成交接，并通过现场演练";
    form.elements.update_note.placeholder="记录已完成的节点、验证材料或下一步";
    function syncMode(){
      const qualitative=form.elements.mode.value==="定性目标";
      for(const name of ["baseline","current","target","unit","measure","stage","criteria","update_note"]){
        const control=form.elements[name];
        control.disabled=qualitative!==["stage","criteria","update_note"].includes(name);
        control.closest("label").hidden=control.disabled;
      }
    }
    form.querySelector(".at-mode").onchange=syncMode;
    syncMode();
  }
  return ()=>{
    const b={kind,org_id:org.id,version:record?.version||0};
    if(kind==="goal") b.mode=form.elements.mode.value;
    for(const f of fields) {
      if(f==="levels"||f==="requirements") b[f]=d.axes.map((_,i)=>Number(form.elements[f+"-"+i].value));
      else if(form.elements[f] && !form.elements[f].disabled){
        const value=form.elements[f].value;
        b[f]=numeric.has(f)?(value===""?null:Number(value)):value;
      }
    }
    if(isTalent)b.member_id=d.member;
    return b;
  };
}

export function grantPanel(out,e,selectedOrg) {
  const esc=v=>e(String(v??""));
  const modes={read:"只读",edit:"可维护",self:"仅本人档案"}, mapNames={all:"全部地图",...maps};
  const users=out.users.filter(u=>u.active), orgLabel=id=>out.orgs.find(o=>o.id===id)?.path||"已停用团队";
  const userLabel=id=>{const u=out.users.find(u=>u.id===id);return u?u.display_name+" ("+u.username+")":"已停用账号";};
  return `<form data-grant-form><div class="at-fields">
    <div class="at-picker"><label for="atlasAccount">授权账号</label>
      <input id="atlasAccount" type="search" role="combobox" autocomplete="off" aria-autocomplete="list"
        aria-expanded="false" aria-controls="atlasAccounts" placeholder="搜索姓名或登录账号">
      <input type="hidden" name="user_id">
      <div id="atlasAccounts" role="listbox" aria-label="可授权账号" hidden>
        ${users.map(u=>`<button type="button" role="option" id="atlas-account-${u.id}" tabindex="-1" data-account="${u.id}" aria-selected="false"><b>${esc(u.display_name)}</b> <small>${esc(u.username)}</small></button>`).join("")}
        <small role="status" hidden>没有匹配的账号</small>
      </div>
    </div>
    <label>授权团队<select name="org_id">${out.orgs.map(o=>`<option value="${o.id}" ${o.id===selectedOrg?"selected":""}>${esc(o.path)}</option>`).join("")}</select></label>
    <label>权限<select name="mode"><option value="read">只读</option><option value="edit">可维护</option></select></label>
    <label>组织范围<select name="subtree"><option value="0">仅本层</option><option value="1">本层及下级</option></select></label></div>
    <footer><p class="at-error" role="alert"></p><button type="submit">保存四图授权</button></footer></form>
    <div class="at-item-head"><h3>现有授权 · ${out.grants.length}</h3><input type="search" data-grant-search aria-label="搜索现有授权" placeholder="搜索姓名或账号"></div>
    <div class="at-grants">${out.grants.map(g=>`<div class="at-grant"><div><b>${esc(userLabel(g.user_id))}</b>
      <small>${esc(orgLabel(g.org_id))} · ${mapNames[g.map_key]} · ${modes[g.mode]} · ${g.subtree?"含下级":"仅本层"}</small></div>
      ${g.map_key==="all"?`<button class="at-minor" type="button" data-change-grant="${g.id}">编辑</button>`:"<small>旧版单图</small>"}
      <button type="button" class="at-minor" data-revoke="${g.id}">撤销</button></div>`).join("")}
      <p class="at-empty" role="status" ${out.grants.length?"hidden":""}>暂无匹配的授权</p></div>`;
}
