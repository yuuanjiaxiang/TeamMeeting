import {radar,growth,climateBars} from "./atlas-charts.js";

export const maps = {business:"业务地图",organization:"组织地图",talent:"人才地图",climate:"氛围地图"};
export const kinds = {goal:"业务目标",project:"关键项目",role:"关键岗位",milestone:"关键事项",follow:"沟通记录",assessment:"能力评估",activity:"团队活动",reflection:"主管复盘"};
export const isoToday = () => { const d=new Date(); return new Date(d-d.getTimezoneOffset()*60000).toISOString().slice(0,10); };
export const empty = msg=>`<p class="at-empty">${msg}</p>`;
export function canTalent(d,p) {
  return p && (["read","edit"].some(k=>d.maps.talent[k].includes(p.org_id)) || d.maps.talent.self.includes(p.org_id) && d.actor===p.user_id);
}

export function mapContent(key,d,s,e) {
  const who=id=>d.people.find(p=>p.id===id), team=id=>d.orgs.find(o=>o.id===id)?.name||"";
  const esc=v=>e(String(v??""));
  const refs=new Map((d.references||[]).map(r=>[r.id,esc(r.team+" · "+r.title)]));
  const parentGoal=id=>refs.has(id)?`<small class="at-reference">上层目标 · ${refs.get(id)}</small>`:"";
  const person=id=>{const p=who(id);return !p?'<span class="at-muted">待配置</span>':canTalent(d,p)?
    `<button type="button" class="at-person" data-person="${id}" title="查看人才地图">${esc(p.name)} ↗</button>`:esc(p.name);};
  const inKind=k=>d.entries.filter(r=>r.kind===k);
  const canWrite=(kind,org,author)=>d.maps[key].edit.includes(org) && (kind!=="follow" || d.actor===author) ||
    key==="talent" && d.member && d.member===d.own_member && ["milestone","follow"].includes(kind) && d.maps.talent.self.includes(org) && d.actor===author;
  const add=(k,label,extra="")=>`<button type="button" class="at-action" data-add="${k}" ${extra}>＋ ${label||kinds[k]}</button>`;
  const edit=r=>r.kind!=="assessment" && canWrite(r.kind,r.org_id,r.author_id)?`<button type="button" class="at-minor" data-edit="${r.id}">编辑</button>`:"";
  const history=r=>`<button type="button" class="at-minor" data-history="${r.id}">版本 ${r.version}</button>`;
  const head=(title,extra="")=>`<header class="at-section-head"><h3>${title}</h3><div>${extra}</div></header>`;
  const stat=(label,value)=>`<span><small>${label}</small><strong>${value}</strong></span>`;
  const hasEdit=!!d.maps[key].edit.length;
  if (key==="business") {
    const goals=inKind("goal"), projects=inKind("project");
    const project=r=>{
      const role=d.related.find(x=>x.id===r.role_id), assessment=(d.abilities||[]).find(x=>x.member_id===r.member_id);
      const gaps=role&&assessment?role.requirements.map((v,i)=>v>assessment.levels[i]?d.axes[i]:null).filter(Boolean):null;
      return `<div class="at-project"><div><span class="at-tag">${esc(r.state)}</span> <b>${esc(r.title)}</b><small>${esc(team(r.org_id))} · ${r.day} 至 ${r.due}</small>${parentGoal(r.goal_id)}</div>
        <div>${person(r.member_id)}<small>${refs.get(r.role_id)||esc(role?.title||"未指定或不可见的岗位")}</small></div>
        <div>${esc(r.output||"尚未填写交付物")}${gaps?`<small>能力对照：${esc(gaps.join("、")||"六项均达到岗位要求")}</small>`:""}</div><div>${edit(r)}</div></div>`;
    };
    return `<div class="at-stats">${stat("业务目标",goals.length)}${stat("关键项目",projects.length)}${stat("受阻项目",projects.filter(p=>p.state==="受阻").length)}</div>
      ${head("目标与项目",hasEdit?add("goal","新增目标")+add("project","新增项目"):"")}
      ${goals.length?`<div class="at-filter"><input type="search" aria-label="搜索业务目标" placeholder="搜索目标、负责人或项目"><select aria-label="按目标类型筛选"><option value="">全部目标</option><option>量化目标</option><option>定性目标</option></select></div>`:""}
      <div class="at-board">${goals.map(g=>{const qualitative=g.mode==="定性目标";
        const pct=g.target===g.baseline?null:Math.round(100*(g.current-g.baseline)/(g.target-g.baseline));
        return `<article class="at-goal" data-mode="${qualitative?"定性目标":"量化目标"}"><div class="at-item-head"><div><small><b class="at-kind">${qualitative?"定性目标":"量化目标"}</b> ${esc(team(g.org_id))} · 截止 ${g.due}</small><h4>${esc(g.title)}</h4></div><div>${edit(g)}${history(g)}</div></div>
        ${qualitative?`<div class="at-outcome"><b class="at-stage" data-stage="${esc(g.stage)}">${esc(g.stage)}</b><small>验收标准</small><p>${esc(g.criteria)}</p>${g.update_note?`<small>里程碑与进展</small><p>${esc(g.update_note)}</p>`:""}</div>`:`
        <div class="at-goal-progress"><div><strong>${g.current}</strong> / ${g.target} ${esc(g.unit)}</div><progress max="100" value="${Math.max(0,Math.min(100,pct??0))}"></progress><b>${pct===null?"不适用":pct+"%"}</b></div>
        <small>基线 ${g.baseline}${g.measure?" · "+esc(g.measure):""}</small>`}
        ${parentGoal(g.goal_id)}<small>负责人 ${person(g.member_id)}</small>
        ${projects.filter(p=>p.goal_id===g.id).map(project).join("")}${hasEdit?add("project","拆分项目",`data-goal="${g.id}"`):""}</article>`;}).join("")||empty("本范围还没有业务目标")}</div><p class="at-empty" data-no-goals hidden>没有匹配的目标，请调整筛选条件。</p>
      ${projects.some(p=>!goals.some(g=>g.id===p.goal_id))?head("其他可见项目")+projects.filter(p=>!goals.some(g=>g.id===p.goal_id)).map(project).join(""):""}`;
  }
  if (key==="organization") {
    const roles=inKind("role"), projects=d.related||[], byId=new Map(roles.map(r=>[r.id,r]));
    const query=s.roleQuery.trim().toLowerCase(), matched=new Set();
    if(query) roles.filter(r=>[r.title,team(r.org_id),who(r.member_id)?.name,who(r.backup)?.name]
      .some(v=>(v||"").toLowerCase().includes(query))).forEach(r=>{
        while(r&&!matched.has(r.id)){matched.add(r.id);r=byId.get(r.parent_role_id);}
      });
    const children=new Map();
    roles.forEach(r=>{const id=byId.has(r.parent_role_id)?r.parent_role_id:0;if(!children.has(id))children.set(id,[]); children.get(id).push(r);});
    const branch=(r)=>{
      if(query&&!matched.has(r.id))return "";
      const child=(children.get(r.id)||[]).filter(n=>!query||matched.has(n.id)), selected=r.id===s.role;
      const collapsed=!query&&s.fold.has(r.id);
      return `<li><div class="at-branch ${selected?"chosen":""}">${child.length?`<button type="button" class="at-twisty" data-fold="${r.id}" aria-label="${collapsed?"展开":"收起"}下级岗位" aria-expanded="${!collapsed}" ${query?"disabled":""}>${collapsed?"▸":"▾"}</button>`:'<span class="at-leaf"></span>'}
        <button class="at-role-pick" type="button" data-role="${r.id}" aria-pressed="${selected}"><b>${esc(r.title)}</b><small>${esc(team(r.org_id))}</small></button>
        <span class="at-tree-person" data-origin-role="${r.id}">${person(r.member_id)}</span></div>${child.length&&!collapsed?`<ul>${child.map(branch).join("")}</ul>`:""}</li>`;
    };
    const picked=byId.get(s.role) || roles.find(r=>r.id===children.get(0)?.[0]?.id); s.role=picked?.id||0;
    return `<div class="at-stats">${stat("关键岗位",roles.length)}${stat("主岗已到位",roles.filter(r=>who(r.member_id)).length)}${stat("暂缺后备",roles.filter(r=>!who(r.backup)).length)}</div>
      ${head("岗位树",`<input type="search" data-role-search aria-label="搜索岗位或员工" placeholder="搜索岗位或员工" value="${esc(s.roleQuery)}">`+(hasEdit?add("role","新增岗位"):""))}
      ${picked?`<div class="at-split"><div class="at-tree"><ul>${(children.get(0)||[]).map(branch).join("")}</ul>${query&&!matched.size?empty("没有匹配的岗位或员工"):""}</div><section class="at-side">
      <div class="at-item-head"><div><small>岗位档案 · ${esc(team(picked.org_id))}</small><h4>${esc(picked.title)}</h4></div><div>${edit(picked)}${history(picked)}</div></div>
      ${refs.has(picked.parent_role_id)?`<small class="at-reference">上级岗位 · ${refs.get(picked.parent_role_id)}</small>`:""}
      <dl class="at-facts"><dt>在岗员工</dt><dd>${person(picked.member_id)}</dd><dt>后备 / 准备度</dt><dd>${person(picked.backup)} · ${esc(picked.readiness)}</dd><dt>培养导师</dt><dd>${person(picked.mentor)}</dd><dt>发展计划</dt><dd>${esc(picked.plan||"未填写")}</dd><dt>复核日期</dt><dd>${picked.review||"未定"}</dd></dl>
      ${radar(d.axes,[{label:"岗位要求",cls:"at-target",values:picked.requirements}])}
      ${head("关联项目")}${projects.filter(p=>p.role_id===picked.id).map(p=>`<div><b>${esc(p.title)}</b><small>${p.day} 至 ${p.due} · ${esc(p.state)}</small></div>`).join("")||empty("暂无可见关联项目")}
      ${hasEdit?add("role","新增下级岗位",`data-parent="${picked.id}"`):""}</section></div>`:empty("还没有岗位，从第一个岗位开始建立岗位树")}`;
  }
  if (key==="talent") {
    const p=who(d.member), es=d.entries, snaps=inKind("assessment"), current=snaps[0], prev=snaps[1];
    const role=(d.roles||[]).find(r=>current?.role_id?r.id===current.role_id:r.member_id===p?.id);
    const editMember=p&&d.maps.talent.edit.includes(p.org_id), self=p&&p.id===d.own_member&&d.maps.talent.self.includes(p.org_id);
    if(!p) return head("员工档案")+empty("当前范围没有可查看的员工");
    const which=`<div class="at-picker">
      <input type="search" role="combobox" aria-label="搜索员工" autocomplete="off" aria-autocomplete="list"
        aria-expanded="false" aria-controls="atlasEmployees" placeholder="搜索员工姓名、岗位或团队">
      <div id="atlasEmployees" role="listbox" aria-label="员工" hidden>
        ${d.people.map(m=>`<button type="button" role="option" id="at-employee-${m.id}" tabindex="-1" data-person="${m.id}" aria-selected="${m.id===p.id}">
          <b>${esc(m.name)}</b> <small>${esc(team(m.org_id))} · ${esc(m.title||"团队成员")}</small></button>`).join("")}
        <small role="status" hidden>当前团队没有匹配的员工</small>
      </div></div>`;
    return `<div class="at-employee"><div><small>${esc(team(p.org_id))}</small><h3>${esc(p.name)}</h3><span>${esc(p.title||"团队成员")}</span></div><div class="at-switch-employee">
      ${s.fromRole?'<button type="button" class="at-minor" data-back-role>返回岗位树</button>':""}${which}</div></div>
      ${head("成长时间线",(editMember||self?add("milestone","记关键事项")+add("follow","记沟通"):"")+(editMember?add("assessment","新增评估"):""))}
      <div class="at-chips">${["all","milestone","follow","assessment"].map(k=>`<button type="button" data-filter-kind="${k}" aria-pressed="${s.kind===k}">${k==="all"?"全部":kinds[k]}</button>`).join("")}</div>
      <ol class="at-timeline">${es.filter(r=>s.kind==="all"||s.kind===r.kind).map(r=>`<li class="at-event-${r.kind}"><time>${r.day}</time><div><small>${kinds[r.kind]}${r.visibility?" · "+esc(r.visibility):""}</small><h4>${esc(r.title||"六项能力评估")}</h4><p>${esc(r.note||r.evidence)}</p>
      ${refs.has(r.role_id)?`<small class="at-reference">关联岗位 · ${refs.get(r.role_id)}</small>`:""}
      ${r.outcome?`<small>结果：${esc(r.outcome)}</small>`:""}${r.next_action||r.review?`<small>跟进：${esc(r.next_action||"待补充")} ${r.review||""}</small>`:""}${edit(r)}${history(r)}</div></li>`).join("")||empty("暂无此类记录")}</ol>
      <div class="at-chart-pair"><section>${head("六维能力对照")}${current||role?radar(d.axes,[{label:"岗位要求",cls:"at-target",values:role?.requirements},{label:"上次评估",cls:"at-prev",values:prev?.levels},{label:"本次评估",cls:"at-now",values:current?.levels}]):empty("尚无岗位要求或评估快照")}</section>
      <section>${head("能力变化",current?`<time data-growth-date>${current.day}</time>`:"")}${growth(snaps,d.axes)}</section></div>`;
  }
  const labels={activity:"团队活动",thanks:"Thank You",moments:"团队时刻"}, month=d.month;
  return `<div class="at-item-head"><h3>团队氛围</h3><input type="month" aria-label="选择氛围月份" data-filter="month" value="${month}"></div>
    <div class="at-stats">${Object.entries(labels).filter(([k])=>d.sources[k]).map(([k,n])=>stat(n,d.months[month][k])).join("")}</div>
    ${head("近六个月")}${climateBars(d.months,d.sources)}${head("本月团队动态",hasEdit?add("activity","记录活动"):"")}
    <ol class="at-timeline">${d.events.filter(v=>v.source!=="thanks").map(v=>`<li><time>${v.day}</time><div><small>${labels[v.source]} · ${esc(team(v.org_id))}</small><h4>${esc(v.title)}</h4>${v.source==="activity"?(()=>{const r=d.entries.find(r=>r.id===v.id);return r?`<p>${esc(r.note)}</p>${edit(r)}`:"";})():""}</div></li>`).join("")||empty("本月暂无可见活动")}</ol>
    ${head("主管复盘",hasEdit?add("reflection","新增复盘"):"")}${inKind("reflection").map(r=>`<article class="at-line"><small>${r.day} · ${esc(team(r.org_id))}</small><p>${esc(r.note)}</p>${edit(r)}${history(r)}</article>`).join("")||empty("本月暂无复盘")}`;
}
