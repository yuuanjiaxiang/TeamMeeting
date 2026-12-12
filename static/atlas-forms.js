import {isoToday,kinds,maps} from "./atlas-render.js";

const spec={
  goal:"member_id title day due baseline current target unit measure stage criteria update_note", project:"title goal_id role_id member_id day due state output",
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
  const orgs=d.orgs.filter(o=>available.has(o.id) && (!isTalent||person?.org_id===o.id));
  if(!orgs.length)throw new Error("当前团队不可编辑");
  const esc=v=>e(String(v??""));
  const opt=(v,t,selected)=>`<option value="${esc(v)}" ${String(v)===String(selected)?"selected":""}>${esc(t)}</option>`;
  const roleRows=(d.roles||[]).concat((d.related||[]).filter(r=>r.kind==="role"),d.entries.filter(r=>r.kind==="role"));
  const goals=d.entries.filter(r=>r.kind==="goal");
  const v={...seed,...record};
  const org=(orgs.find(o=>o.id===v.org_id)||orgs.find(o=>o.id===d.selected)||orgs[0]).id;
  const renderSelect=(field,oid,value)=>{
    const selectedOrg=d.orgs.find(o=>o.id===oid);
    let rows=[];
    if (["member_id","backup","mentor"].includes(field)) rows=people.filter(p=>p.org_id===oid ||
      selectedOrg && d.orgs.find(o=>o.id===p.org_id)?.path.startsWith(selectedOrg.path+"/")).map(p=>[p.id,p.name]);
    if(field==="role_id")rows=roleRows.filter(r=>r.org_id===oid ||
      selectedOrg?.path.startsWith((d.orgs.find(o=>o.id===r.org_id)?.path||"!")+"/")).map(r=>[r.id,r.title]);
    if(field==="parent_role_id" || field==="goal_id") {
      const candidate=field==="goal_id"?goals:roleRows;
      rows=candidate.filter(r=>{const parent=d.orgs.find(o=>o.id===r.org_id);
        return parent && selectedOrg && (parent.id===oid||selectedOrg.path.startsWith(parent.path+"/")) && r.id!==record?.id;
      }).map(r=>[r.id,r.title]);
    }
    if(record && value && !rows.some(x=>x[0]===value)) rows.push([value,"保留已有的关联"]);
    return opt("",field==="parent_role_id"?"无（顶层岗位）":"未指定",value)+rows.map(x=>opt(x[0],x[1],value)).join("");
  };
  function input(name) {
    let val=v[name]??(name==="day"?isoToday():""), label=name==="member_id" && kind==="role"?"在岗员工":labels[name];
    if(name==="levels"||name==="requirements") return `<fieldset class="at-ratings"><legend>${label}</legend>${d.axes.map((a,i)=>`<label>${a}<select name="${name}-${i}" required>${opt("","请选择",val[i])}${[1,2,3,4,5].map(n=>opt(n,n+" 级",val[i])).join("")}</select></label>`).join("")}</fieldset>`;
    let field;
    if(long.has(name))field=`<textarea name="${name}" maxlength="1200" rows="3" ${["note","evidence","criteria"].includes(name)?"required":""}>${esc(val)}</textarea>`;
    else if(lists[name])field=`<select name="${name}">${lists[name].map(o=>opt(o,o,val)).join("")}</select>`;
    else if(["day","due","review"].includes(name)) field=`<input name="${name}" type="date" value="${esc(val)}" ${name!=="review"?"required":""}>`;
    else if(["baseline","current","target"].includes(name))field=`<input type="number" step="any" required name="${name}" value="${esc(val)}">`;
    else if(numeric.has(name))field=`<select name="${name}" data-scoped>${renderSelect(name,org,val)}</select>`;
    else field=`<input name="${name}" maxlength="100" required value="${esc(val)}">`;
    return `<label class="${long.has(name)?"at-wide":""}">${label}${field}</label>`;
  }
  form.innerHTML=`<div class="at-fields"><label>所属团队<select name="org_id" ${record||isTalent?"disabled":""}>${orgs.map(o=>opt(o.id,o.path,org)).join("")}</select></label>${fields.map(input).join("")}</div>`;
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
  const orgInput=form.elements.org_id;
  orgInput.addEventListener("change",()=>form.querySelectorAll("[data-scoped]").forEach(el=>{el.innerHTML=renderSelect(el.name,Number(orgInput.value),el.value);}));
  return ()=>{
    const b={kind,org_id:Number(orgInput.value),version:record?.version||0};
    if(kind==="goal") b.mode=form.elements.mode.value;
    for(const f of fields) {
      if(form.elements[f]?.disabled)continue;
      if(f==="levels"||f==="requirements") b[f]=d.axes.map((_,i)=>Number(form.elements[f+"-"+i].value));
      else {const value=form.elements[f].value;b[f]=numeric.has(f)?(value===""?null:Number(value)):value;}
    }
    if(isTalent)b.member_id=d.member;
    return b;
  };
}

export function grantPanel(out,e) {
  const esc=v=>e(String(v??""));
  const modes={read:"只读",edit:"可维护",self:"仅本人档案"}, mapNames={all:"全部地图",...maps};
  const opts=(arr)=>arr.map(([v,n])=>`<option value="${esc(v)}">${esc(n)}</option>`).join("");
  const users=out.users.filter(u=>u.active), orgLabel=id=>out.orgs.find(o=>o.id===id)?.path||"已停用团队";
  const userLabel=id=>{const u=out.users.find(u=>u.id===id);return u?u.display_name+" ("+u.username+")":"已停用账号";};
  return `<form data-grant-form><div class="at-fields"><label>授权账号<select name="user_id" required><option value="">选择账号</option>${opts(users.map(u=>[u.id,userLabel(u.id)]))}</select></label>
    <label>授权团队<select name="org_id">${opts(out.orgs.map(o=>[o.id,o.path]))}</select></label><label>地图<select name="map_key">${opts(Object.entries({...maps,all:"全部地图"}))}</select></label>
    <label>权限<select name="mode">${opts(Object.entries(modes))}</select></label><label><span>组织范围</span><select name="subtree"><option value="0">仅本层</option><option value="1">本层及下级</option></select></label></div>
    <footer><p class="at-error" role="alert"></p><button type="submit">保存授权</button></footer></form>
    <h3>现有授权 · ${out.grants.length}</h3><div class="at-grants">${out.grants.map(g=>`<div class="at-grant"><div><b>${esc(userLabel(g.user_id))}</b><small>${esc(orgLabel(g.org_id))} · ${mapNames[g.map_key]} · ${modes[g.mode]} · ${g.subtree?"含下级":"仅本层"}</small></div><button class="at-minor" type="button" data-change-grant="${g.id}">编辑</button><button type="button" class="at-minor" data-revoke="${g.id}">撤销</button></div>`).join("")||'<p class="at-empty">尚未向其他账号授权</p>'}</div>`;
}
