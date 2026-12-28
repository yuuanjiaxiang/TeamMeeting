// Calendar days are local to the team. UTC arithmetic avoids shifts across DST changes.
export function today() {
  const now = new Date();
  return new Date(now - now.getTimezoneOffset()*60000).toISOString().slice(0,10);
}

export function shiftDay(day, delta) {
  const date = new Date(day+"T00:00Z");
  date.setUTCDate(date.getUTCDate()+delta);
  return date.toISOString().slice(0,10);
}

export function period(center, days) {
  const from = shiftDay(center, -Math.floor(days/2));
  return {from, to:shiftDay(from,days-1)};
}

// Older calendar responses contain a year of nodes without a trunk catalog.
// Recover the branch names before filtering so other branches stay selectable.
export function normalizeCalendar(data, range, trunk) {
  if (!Array.isArray(data?.nodes) || (data.feature_plans != null && !Array.isArray(data.feature_plans))) {
    throw new Error("版本排期数据不完整，请重新加载或检查服务版本");
  }
  const plans = data.feature_plans ?? [];
  const branches = new Map();
  for (const t of Array.isArray(data.trunks) ? data.trunks : []) {
    if (t?.code) branches.set(t.code,t);
  }
  let {previous, next} = data;
  const visible = item => {
    if (!item?.trunk || typeof item.stamp !== "string" || !/^\d{4}-\d\d-\d\d/.test(item.stamp)) {
      throw new Error("版本排期缺少分支或转测日期，请检查服务版本");
    }
    const code = item.trunk;
    if (!branches.has(code)) branches.set(code,{code,name:item.model || code});
    if (trunk && code !== trunk && item.origin_trunk !== trunk) return false;
    const day = item.stamp.slice(0,10);
    if (day < range.from && (!previous || day > previous)) previous = day;
    if (day > range.to && (!next || day < next)) next = day;
    return day >= range.from && day <= range.to;
  };
  const nodes = data.nodes.filter(visible);
  const feature_plans = plans.filter(visible);
  return {...data, nodes, feature_plans, trunks:[...branches.values()], previous, next,
    methods:Array.isArray(data.methods) ? data.methods : []};
}

const colors = ["#2767c9", "#7750ca", "#008379", "#be6219", "#485bcc", "#b44073"];
const shortDate = day => day?.slice(5,10).replace("-","/") || "待定";
const distance = (a,b) => (Date.parse(b)-Date.parse(a))/86400000;
const branchIcon = `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2">
  <circle cx="6" cy="18" r="2.6"/><circle cx="18" cy="6" r="2.6"/><circle cx="6" cy="6" r="2.6"/>
  <path d="M6 8.5v7M18 8.5c0 6.5-9 1-12 7"/></svg>`;

export const flowId = p => p.route ? -p.route : p.intent ? "i"+p.intent : "u"+(p.rev_id ?? p.pending);
export const destination = n => n.trunk ? n.trunk+(n.main_version ? " · "+n.main_version : " · 版本待定") : "待选分支";

export function withFeaturePlans(data) {
  const plans = data.flows ?? data.feature_plans ?? [];
  const features = plans.map(p => ({
    ...p, id:flowId(p), lane:"f"+flowId(p), flow:true,
    test_plan:data.flows ? p.feature_test_plan : p.stamp
  }));
  return {...data, nodes:[...data.nodes,...features]};
}

// Align builds on the same day, but only reserve label space for collisions
// on the SAME trunk. Feature rows never stretch adjacent calendar days.
export function layout(data,range,width) {
  const names = width > 1160 ? 244 : width > 800 ? 215 : 180;
  const left = names + 57, right = 62;
  const span = distance(range.from,range.to);
  const buckets = new Map(), active = new Set(), children = new Map();
  const mainNodes = data.nodes.filter(n=>!n.flow);
  for (const n of mainNodes) {
    const day = n.stamp.slice(0,10);
    if (!buckets.has(day)) buckets.set(day,new Map());
    const byLane = buckets.get(day);
    if (!byLane.has(n.trunk)) byLane.set(n.trunk,[]);
    byLane.get(n.trunk).push(n);
    active.add(n.trunk);
  }
  const flow = data.nodes.filter(n=>n.flow);
  for (const n of flow) {
    const parent = n.origin_trunk || n.trunk;
    if (!children.has(parent)) children.set(parent,[]);
    children.get(parent).push(n);
    active.add(parent);
    if (n.trunk) active.add(n.trunk);
  }
  const lanes = new Map(), events = [], rows = [];
  const trunks = data.trunks.map((t,i)=>({...t,color:colors[i%colors.length]})).filter(t=>active.has(t.code));
  for (const code of active) if (!trunks.some(t=>t.code===code)) trunks.push({code,name:code,color:colors[0]});
  let y = 38;
  function row(item,h) {
    const lane = {...item, y:y+h/2, height:h};
    lanes.set(lane.code,lane);
    rows.push(lane);
    y += h;
    return lane;
  }
  for (const t of trunks) {
    row({...t,buildXs:[]},64);
    for (const n of children.get(t.code) || []) row({code:n.lane,feature:true,n,color:t.color},56);
  }
  const days = [], builds = new Map();
  for (const [day, byLane] of buckets) {
    for (const list of byLane.values()) list.sort((a,b)=>a.stamp.localeCompare(b.stamp) || a.id-b.id);
    builds.set(day,Math.max(...[...byLane.values()].map(a=>a.length)));
  }
  // Stretch only as far as needed. Reserve all date positions for insertion
  // hit testing even on a one-day graph with several builds.
  function positions(scale) {
    const last = new Map(), result = new Map();
    let x = left;
    for (let i=0; i<=span; i++) {
      const day = shiftDay(range.from,i), group = buckets.get(day);
      if (group) for (const key of group.keys()) x = Math.max(x, (last.get(key) ?? -200)+110);
      const end = x+((builds.get(day) || 1)-1)*110;
      if (group) for (const [key,list] of group) last.set(key,x+(list.length-1)*110);
      result.set(day,{day,x,last:end});
      x = end+scale;
    }
    return result;
  }
  const minScale = 22;
  let lo = minScale, hi = Math.max(lo,(width-left-right)/Math.max(span,1));
  for (let i=0;i<10 && hi-lo>.01;i++) {
    const mid = (lo+hi)/2;
    if (positions(mid).get(range.to).last+right>width) hi=mid;
    else lo=mid;
  }
  const coords = positions(lo);
  const full = Math.max(width,Math.ceil(coords.get(range.to).last+right));
  const dayX = day => day<range.from ? names+4 : day>range.to ? full-5 : coords.get(day).x;
  for (const [day,slot] of coords) {
    const group = buckets.get(day);
    if (!group) continue;
    days.push(slot);
    for (const [trunk,list] of group) list.forEach((n,i)=>{
      const lane=lanes.get(trunk), x=slot.x+i*110;
      lane.buildXs.push(x);
      events.push({n,x,lane});
    });
  }
  for (const n of flow) events.push({n,lane:lanes.get(n.lane),x:dayX(n.stamp.slice(0,10))});
  return {lanes,rows,width:full,height:y+8,names,scale:lo,events,days,dayX,range};
}

export function dayBoundaries(graph,range) {
  const slots = new Map(graph.days.map(d=>[d.day,d.last])), result = [];
  for (let d=range.from;d<range.to;d=shiftDay(d,1)) {
    result.push(Math.round(((slots.get(d) ?? graph.dayX(d))+graph.dayX(shiftDay(d,1)))/2));
  }
  return result;
}

function insertionTracks(graph,range,e) {
  return `<div class="rl-tracks" data-from="${range.from}" data-bounds="${dayBoundaries(graph,range).join(",")}">
    ${graph.rows.filter(t=>!t.feature).map(t=>`<button class="rl-add-track" type="button" data-lane="${e(t.code)}"
      aria-label="在${e(t.name || t.code)}添加版本" style="top:${t.y}px;--branch:${t.color}">
      <span aria-hidden="true"><b>+</b><small></small></span></button>`).join("")}</div>`;
}

function ruler(g,now) {
  const {range,scale,dayX} = g;
  const step = [1,2,3,5,10,15].find(n=>n*scale>=61) || 15;
  const ticks=[], grid=[];
  const todayX=now>=range.from && now<=range.to ? dayX(now) : null;
  for (let day=range.from,i=0;day<=range.to;day=shiftDay(day,1),i++) {
    const x=dayX(day);
    if (day!==now && i%step) continue;
    if (day!==now && todayX!=null && Math.abs(x-todayX)<72) continue;
    const current=day===now;
    ticks.push(`<time class="rl-day${current?" rl-now":""}" datetime="${day}" style="left:${x}px">${current?"今天 ":""}${shortDate(day)}</time>`);
    grid.push(`<i class="rl-gridline${current?" is-now":""}" style="left:${x}px"></i>`);
  }
  return `<div class="rl-ruler"><strong>分支 / 特性</strong><div>${ticks.join("")}</div></div>${grid.join("")}`;
}

function version({n,x,lane},selected,e,source) {
  const when = n.test_plan ? "预计转测" : n.tested ? "实际转测" : n.packed ? "实际出包" : "计划出包";
  const hint = `${n.trunk} · ${n.version} · ${when} ${n.stamp.slice(0,10)} · 随包 ${n.actual||0} / 计划 ${n.planned||0}`;
  return `<div class="rl-leaf${n.id===source?" source":""}" style="left:${x}px;top:${lane.y}px;--branch:${lane.color}">
    <button class="rl-node" data-node="${n.id}" aria-pressed="${n.id===selected}" title="${e(hint)}" aria-label="${e(hint)}">
      <b>${e(n.version)}</b><small>${shortDate(n.stamp)}</small></button>
    ${n.branches?`<button class="rl-children" data-branches="${n.id}" aria-haspopup="dialog"
      aria-label="${e(n.trunk+" "+n.version)} 的 ${n.branches} 个特性分支">${n.branches}</button>`:""}</div>`;
}

const mode = n => n.merged ? "merged" : n.trunk ? "planned" : "open";
const grade = n => n.merged ? "已合入" : n.trunk ? "预计合入" : "待安排";
const origin = n => n.origin_trunk ? [n.origin_trunk,n.origin_version].filter(Boolean).join(" · ") : "来源待定";
const hint = n => [n.name,n.branch,n.version,"拉出自 "+origin(n),n.forked_at?.slice(0,10) || "拉出日期待定",
  "预计转测 "+(n.test_plan?.slice(0,10) || "待定"),grade(n)+" "+destination(n),(n.merged || n.plan)?.slice(0,10) || "日期待定"].filter(Boolean).join("  /  ");

function badge(t,e,selected) {
  const style=`top:${t.y}px;--branch:${t.color};height:${t.height}px`;
  if (!t.feature) return `<div class="rl-branch" style="${style}" title="${e(t.name || t.code)}">${branchIcon}
    <b>${e(t.code)}</b>${t.name && t.name!==t.code ? `<span>${e(t.name)}</span>`:""}</div>`;
  const n=t.n;
  return `<button class="rl-caption ${mode(n)}${n.id===selected?" active":""}" style="${style}" data-select-flow="${n.id}" title="${e(hint(n))}">
    <b>${e(n.name || n.branch || n.version)}</b><small>${e(origin(n))} → ${e(destination(n))}</small></button>`;
}

// A package identifies the source, but the fork marker always uses the feature's date.
// Routes that share a source share the vertical part of the connector.
function forkLink(n, fork, y, g, versions, selected) {
  if (!fork?.visible || !n.origin_trunk) return "";
  const source=g.lanes.get(n.origin_trunk);
  const node=versions.get(n.origin);
  if (!source || source.feature || (node && node.lane!==source)) return "";
  const {x}=fork, sy=source.y;
  // The source package may be outside the window or hidden by a target filter.
  // In that case leave the correct branch at the fork date, with no invented node.
  const sx=node?.x ?? x;
  const bend=Math.min(sx,x-44), radius=14;
  const d=`M${sx} ${sy} C${sx} ${sy+24} ${bend} ${sy+22} ${bend} ${sy+35} V${y-radius} Q${bend} ${y} ${bend+radius} ${y} H${x}`;
  const active=selected===n.id || (node && selected===node.n.id);
  return `<g class="rl-origin${active?" active":""}" data-link-flow="${n.id}" data-source="${node?.n.id ?? ""}" stroke="${source.color}">
    <path class="rl-entry-path" d="${d}"/>
    ${node ? "" : `<circle cx="${sx}" cy="${sy}" r="4" fill="white"/>`}</g>`;
}

// Return to the destination rail on the merge date, independent of its package date.
// Start the SVG path at the tip so shared dashed segments stay in phase.
function mergeLink(n, merge, y, g, selected, color) {
  const target=g.lanes.get(n.trunk);
  if (!merge?.visible || !n.trunk || !target || target.feature) return "";
  const {x}=merge, direction=Math.sign(target.y-y);
  // Keep the milestone fixed even if the arrowhead must clear a version card.
  // Adjacent build centers on one rail are at least 110 px apart.
  const build=target.buildXs.find(b=>Math.abs(b-x)<54);
  const tipX=build==null ? x : build+(x<build ? -54 : 54);
  const tip=target.y-direction*3;
  // Separate upward and downward traffic and leave the date label clear.
  const bend=Math.min(g.width-5,x+(direction>0 ? 74 : 53));
  const r=14;
  const d=`M${tipX} ${tip} v${-direction*8} C${tipX} ${tip-direction*24} ${bend} ${tip-direction*19} ${bend} ${tip-direction*34} V${y+direction*r} Q${bend} ${y} ${bend-r} ${y} H${x}`;
  const active=n.id===selected || (n.target!=null && n.target===selected);
  return `<g class="rl-return ${mode(n)}${active?" active":""}" data-link-flow="${n.id}" data-target-node="${n.target ?? ""}" stroke="${color}">
    <path class="rl-return-path" d="${d}"${n.merged ? "" : ' stroke-dasharray="6 5"'}/>
    <path class="rl-return-head" d="M${tipX} ${tip} l-5 ${-direction*8} h10 Z" fill="${color}" stroke="none"/></g>`;
}

// Keep the marks at their true positions even when their labels must share a line.
function flowRow({n,lane},g,versions,selected,e) {
  const {y}=lane, {range,dayX,names,width}=g;
  const active=n.id===selected, state=mode(n);
  const color=n.merged ? "#008466" : n.trunk ? "#bf650b" : "#758399";
  const start=n.forked_at, test=n.test_plan, end=n.merged || n.plan;
  const events=[];
  function add(kind,date,text) {
    if (!date) return;
    const day=date.slice(0,10);
    events.push({kind, x:dayX(day), visible:day>=range.from && day<=range.to, text:text+" "+shortDate(day)});
  }
  add("fork",start,"拉出");
  add("test",test,"转测");
  add("merge",end,grade(n));
  const paths=[], labels=[];
  if (events.length>1) {
    // A later transfer is still visible, but it cannot move the merge endpoint.
    const span=start && end ? events.filter(t=>t.kind!=="test") : events;
    const xs=span.map(event=>event.x);
    paths.push(`<path class="rl-span" d="M${Math.min(...xs)} ${y} H${Math.max(...xs)}" stroke="${color}"${n.merged ? "" : ' stroke-dasharray="6 5"'}/>`);
  }
  for (const event of events.filter(t=>t.visible)) {
    const {kind,x}=event;
    if (kind==="test") {
      paths.push(`<path class="rl-test-mark" d="M${x} ${y-6} l6 6 -6 6 -6 -6 Z" stroke="#326bce" fill="white"/>`);
    } else {
      const fork=kind==="fork";
      paths.push(`<circle class="rl-${kind}-mark" cx="${x}" cy="${y}" r="${fork?4:5}" stroke="${fork?lane.color:color}" fill="${!fork && n.merged?color:"white"}"/>`);
    }
    if (kind==="merge" && labels[0]?.kind==="fork" && Math.abs(x-labels[0].x)<100) {
      const first=labels.shift();
      labels.push({...event,x:(x+first.x)/2,text:first.text+" · "+event.text});
    } else labels.push(event);
  }
  if (!labels.length) labels.push({kind:"pending",x:g.dayX(shiftDay(range.from,Math.floor(distance(range.from,range.to)/2))),
    text:events.length ? "跨时段" : "日期待定"});
  const svg=`<g data-line="${n.id}" class="rl-flow ${state}${active?" active":""}">${paths.join("")}</g>`;
  const control=`<div class="rl-flow-row ${state}" style="top:${y}px;--branch:${color}">
    ${labels.map(({kind,x,text},i)=>{
      const primary=i===labels.length-1;
      const attrs=primary ? `data-node="${n.id}" aria-pressed="${active}" aria-label="${e(hint(n))}"` : `data-select-flow="${n.id}"`;
      const margin=text.includes(" · ")?104:55;
      return `<button class="rl-flow-label rl-${kind}-label${primary?" rl-node":""}" ${attrs} title="${e(hint(n))}"
        style="left:${Math.max(names+margin,Math.min(width-margin,x))}px">${e(text)}</button>`;
    }).join("")}
  </div>`;
  const link=forkLink(n,events.find(t=>t.kind==="fork"),y,g,versions,selected)
    + mergeLink(n,events.find(t=>t.kind==="merge"),y,g,selected,color);
  return {link,svg,control};
}

export function timeline(data,selected,range,now,e,width=1200,writable=false) {
  if (!data.nodes.length) {
    const jump=(day,text)=>day ? `<button data-locate="${e(day)}">${text} · ${e(day)}</button>` : "";
    return `<div class="rl-empty">当前时段暂无版本 ${jump(data.previous,"上一版")}${jump(data.next,"下一版")}
      ${writable?'<button data-preset>＋ 预设版本</button>':""}</div>`;
  }
  const g=layout(data,range,width);
  const main=g.events.filter(t=>!t.n.flow);
  const versions=new Map(main.map(t=>[t.n.id,t]));
  const source=data.nodes.find(n=>n.flow && n.id===selected)?.origin;
  const flows=g.events.filter(t=>t.n.flow).map(t=>flowRow(t,g,versions,selected,e));
  const lines=g.rows.map(t=>`<div class="${t.feature?"rl-row-bg":"rl-rail-bg"}${t.feature && t.n.id===selected?" active":""}" style="top:${t.y}px;height:${t.height}px;--branch:${t.color}"
    ${t.feature ? `data-band="${t.n.id}"`:""}>${t.feature?"":'<div class="rl-track"></div>'}</div>`).join("");
  return `<div class="rl-canvas" data-scale="${g.scale}" style="width:${g.width}px;height:${g.height}px;--names:${g.names}px">
    ${ruler(g,now)}
    <div class="rl-clip"><div class="rl-motion">${lines}
      <svg class="rl-forks" width="${g.width}" height="${g.height}" fill="none" stroke-width="2.3" stroke-linecap="round" aria-hidden="true">
        <g class="rl-links">${flows.map(r=>r.link).join("")}</g>${flows.map(r=>r.svg).join("")}</svg>
      ${writable ? insertionTracks(g,range,e) : ""}${main.map(t=>version(t,selected,e,source)).join("")}${flows.map(r=>r.control).join("")}
    </div></div>
    <div class="rl-names">${g.rows.map(t=>badge(t,e,selected)).join("")}</div>
  </div>`;
}


// A drag first travels across crowded releases. Beyond either edge, move the
// calendar by the remaining distance. Only request data when the gesture ends.
export function bindTimeline(view, move, resize, add) {
  let start, dragged = false, offset = 0, timer, lastWidth = view.clientWidth;
  const observer = new ResizeObserver(() => {
    if (view.clientWidth && lastWidth !== view.clientWidth) {
      lastWidth = view.clientWidth;
      resize();
    }
  });
  observer.observe(view);
  function reset(hold=false) {
    clearTimeout(timer);
    start = null;
    offset = 0;
    view.classList.remove("dragging");
    if (!hold) view.firstElementChild?.style.removeProperty("--drag");
  }
  function pan(pixels) {
    const max = view.scrollWidth-view.clientWidth;
    const x = Math.min(max, Math.max(0,pixels));
    view.scrollLeft = x;
    offset = pixels-x;
    view.firstElementChild?.style.setProperty("--drag", -offset+"px");
  }
  function finish() {
    const scale = Number(view.firstElementChild?.dataset.scale) || view.clientWidth / Number(view.dataset.days);
    const delta = Math.sign(offset)*Math.min(Number(view.dataset.days),Math.round(Math.abs(offset)/scale));
    const commit = Math.abs(offset) >= 12 && delta;
    // The current frame stays at the drop point while its replacement loads.
    reset(commit);
    if (commit) move(delta);
  }
  view.addEventListener("keydown", ev => {
    if (!["ArrowLeft","ArrowRight"].includes(ev.key) || ev.altKey || ev.metaKey || ev.ctrlKey) return;
    ev.preventDefault();
    const direction = ev.key === "ArrowRight" ? 1 : -1;
    const boundary = direction > 0 ? view.scrollWidth-view.clientWidth : 0;
    if (Math.abs(view.scrollLeft-boundary)<1) move(direction*Math.max(1,Math.round(Number(view.dataset.days)/6)));
    else view.scrollLeft += direction*view.clientWidth*.65;
  });
  view.addEventListener("pointerdown", ev => {
    if (!ev.isPrimary || ev.button !== 0) return;
    reset();
    dragged = false;
    start = {x:ev.clientX, y:ev.clientY, origin:view.scrollLeft, id:ev.pointerId};
  });
  view.addEventListener("pointermove", ev => {
    const lane = ev.target.closest("[data-lane]");
    if (lane && !ev.buttons) {
      const point = locate(lane,ev.clientX);
      lane.style.setProperty("--cursor",point.left+"px");
      lane.querySelector("small").textContent = shortDate(point.date);
    }
    if (start?.id !== ev.pointerId || !ev.buttons) return;
    const dx = ev.clientX-start.x;
    if (!dragged) {
      if (Math.abs(dx) < Math.max(6,Math.abs(ev.clientY-start.y))) return;
      view.setPointerCapture(ev.pointerId);
      view.classList.add("dragging");
      dragged = true;
    }
    pan(start.origin-dx);
  });
  view.addEventListener("pointerup", ev => {
    if (start?.id === ev.pointerId) finish();
  });
  view.addEventListener("pointercancel",()=>reset());
  view.addEventListener("lostpointercapture",()=>{ if (start) reset(); });
  view.addEventListener("pointerleave", () => { if (!dragged) start=null; });
  function locate(lane, clientX) {
    const holder = lane.parentElement;
    const x = clientX-holder.getBoundingClientRect().left;
    const bounds = holder.dataset.bounds.split(",").map(Number);
    const index = bounds.findIndex(edge=>x<edge);
    return {date:shiftDay(holder.dataset.from,index<0 ? bounds.length : index),
      left:clientX-lane.getBoundingClientRect().left};
  }
  view.addEventListener("click", ev => {
    if (dragged && ev.detail) { ev.preventDefault(); ev.stopPropagation(); }
    else if (add && !view.hasAttribute("aria-busy")) {
      const lane = ev.target.closest("[data-lane]");
      if (lane) add(lane.dataset.lane,ev.detail ? locate(lane,ev.clientX).date : "");
    }
  },true);
  view.addEventListener("wheel", ev => {
    if (start || ev.ctrlKey || (Math.abs(ev.deltaX)<=Math.abs(ev.deltaY) && !ev.shiftKey)) return;
    ev.preventDefault();
    const unit = ev.deltaMode===1 ? 16 : ev.deltaMode===2 ? view.clientWidth : 1;
    pan(view.scrollLeft+offset+(ev.deltaX || ev.deltaY)*unit);
    clearTimeout(timer);
    timer = setTimeout(finish,125);
  }, {passive:false});
  return () => { reset(); observer.disconnect(); };
}
