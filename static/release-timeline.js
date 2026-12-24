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
  const from = shiftDay(center, -days/2);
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
  const origins = new Set(nodes.map(n=>n.id));
  const forks = data.forks?.filter(f=>origins.has(f.origin));
  return {...data, nodes, feature_plans, forks, trunks:[...branches.values()], previous, next,
    methods:Array.isArray(data.methods) ? data.methods : []};
}

const colors = ["#0883ca", "#8050d6", "#008c7c", "#d77724", "#4157d5", "#c34379"];
const shortDate = day => day.slice(5,10).replace("-","/");
const distance = (a,b) => (Date.parse(b)-Date.parse(a))/86400000;
const branchIcon = `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2">
  <circle cx="6" cy="18" r="2.6"/><circle cx="18" cy="6" r="2.6"/><circle cx="6" cy="6" r="2.6"/>
  <path d="M6 8.5v7M18 8.5c0 6.5-9 1-12 7"/></svg>`;

// Calendar nodes keep their positive package IDs. Negative IDs only identify
// feature deliveries in the view and must never be sent to the package API.
export function withFeaturePlans(data) {
  if (!data.feature_plans?.length && !data.forks) return data;
  const lanes = new Map();
  const origins = new Map(data.nodes.map(n=>[n.id,{...n, forks:[]}]));
  // One branch per feature, not per revision, transfer date or target package.
  for (const f of data.forks || []) {
    const source = origins.get(f.origin);
    if (!source) continue;
    if (!lanes.has(f.feature)) {
      const lane = {code:-f.feature, name:f.branch, feature:true, fork:f, routes:[],
        origin:f.origin, origin_trunk:source.trunk, origin_version:source.version};
      lanes.set(f.feature,lane);
      source.forks.push(lane);
    }
    if (f.route) lanes.get(f.feature).routes.push(f);
  }
  const features = (data.feature_plans || []).map(plan => {
    if (!lanes.has(plan.feature)) lanes.set(plan.feature,{code:-plan.feature, name:plan.branch, feature:true, routes:[],
      origin:plan.origin, origin_trunk:plan.origin_trunk, origin_version:plan.origin_version});
    const lane = lanes.get(plan.feature);
    if (!lane.fork) lane.routes.push(plan);
    return {...plan, id:-plan.route, lane:-plan.feature, test_plan:plan.stamp};
  });
  if (data.forks) for (const n of origins.values()) n.forkCount = n.forks.length;
  return {...data, trunks:[...data.trunks,...lanes.values()], nodes:[...origins.values(),...features]};
}

// Preserve the calendar spacing, expanding only crowded dates. Parallel releases
// on a day share the first slot. Subsequent builds of one product need their own.
export function layout(data, range, width) {
  const active = new Set(), dates = new Map();
  for (const n of data.nodes) {
    const day = n.stamp.slice(0,10);
    const lane = n.lane ?? n.trunk;
    active.add(lane);
    if (!dates.has(day)) dates.set(day,new Map());
    const group = dates.get(day);
    if (!group.has(lane)) group.set(lane,[]);
    group.get(lane).push(n);
  }
  // Colors belong to the catalog, not the subset in the current date range.
  const trunks = data.trunks.map((t,i) => ({...t, color:colors[i%colors.length]}))
    .filter(t => t.fork || active.has(t.code));
  const primary = trunks.filter(t=>!t.feature);
  const named = primary.filter(t => /^(main|master|主线|主干)$/i.test(t.code) || /^(主线|主干)$/.test(t.name));
  const main = primary.length === 1 ? primary[0] : named.length === 1 ? named[0] : null;
  // Keep each trunk and its children together below a single sticky date ruler.
  const pitch = 64;
  const top = 38 + pitch/2;
  const children = new Map();
  for (const lane of trunks.filter(t=>t.feature)) {
    if (!children.has(lane.origin_trunk)) children.set(lane.origin_trunk,[]);
    children.get(lane.origin_trunk).push(lane);
  }
  const rows = [];
  for (const parent of primary) {
    rows.push(parent);
    if (children.has(parent.code)) {
      rows.push(...children.get(parent.code));
      children.delete(parent.code);
    }
  }
  for (const group of children.values()) rows.push(...group);
  const lanes = new Map();
  let height = 38;
  rows.forEach(lane => {
    const rowHeight = Math.max(pitch,(lane.routes?.length || 0)*26+10);
    lanes.set(lane.code,{...lane,rowHeight,y:height+rowHeight/2});
    height += rowHeight;
  });

  const span = Math.max(1,distance(range.from,range.to));
  const rail = width < 970 ? 176 : 232;
  const results = rows.some(t=>t.feature) ? (width < 970 ? 182 : 238) : 0;
  const left = rail+56, right = results+56;
  const space = Math.max(260, width-left-right);
  const scale = space/span;
  const gap = results ? 110 : 142;
  const days = [], events = [];
  let slots = 0;
  for (const day of [...dates.keys()].sort()) {
    const groups = [...dates.get(day).values()];
    // Reserve a non-date slot for a fork, even when no transfer was scheduled.
    const count = Math.max(...groups.map(builds=>builds.reduce((n,b)=>n+(b.forks?.length ? 2 : 1),0)));
    days.push({day, groups, count});
    slots += count;
  }
  // Reserve the remaining slots before placing a date. Use spare space in
  // the window before adding a horizontal scrollbar.
  const extent = Math.max(space,(slots-1)*gap);
  let next = left;
  for (const column of days) {
    const {day,groups,count} = column;
    const ideal = left+distance(range.from,day)*scale;
    const latest = left+extent-(slots-1)*gap;
    const x = Math.max(next,Math.min(ideal,latest));
    column.x = x;
    column.last = x+(count-1)*gap;
    for (const builds of groups) {
      builds.sort((a,b) => a.stamp.localeCompare(b.stamp) || a.id-b.id);
      let cursor = x;
      for (const n of builds) {
        events.push({n, x:cursor, lane:lanes.get(n.lane ?? n.trunk)});
        for (const child of n.forks || []) lanes.get(child.code).x = cursor+gap;
        cursor += n.forks?.length ? 2*gap : gap;
      }
    }
    next = x + count*gap;
    slots -= count;
  }
  // Place the today marker between the actual expanded date columns.
  const dayX = day => {
    const a = days.findLast(d=>d.day<day) || {day:range.from,last:left-30};
    const b = days.find(d=>d.day>=day) || {day:range.to,x:left+extent+30};
    if (b.day===day) return b.x;
    return a.last+(b.x-a.last)*distance(a.day,day)/distance(a.day,b.day);
  };
  const parents = new Map(events.filter(item=>!item.lane.feature).map(item=>[item.n.id,item]));
  let widthEnd = left+extent;
  const returns = new Map();
  for (const lane of lanes.values()) {
    if (!lane.routes) continue;
    let edge = left+extent;
    lane.targets = lane.routes.filter(r=>lane.fork || parents.has(r.target)).map(route => {
      const target = parents.get(route.target);
      if (target) {
        const link = {route, x:target.x, y:target.lane.y, from:lane.y};
        if (!returns.has(target.x)) returns.set(target.x,[]);
        returns.get(target.x).push(link);
        return link;
      }
      edge += gap;
      widthEnd = Math.max(widthEnd,edge);
      return {route, x:edge, y:lane.y, outside:true};
    });
  }
  // Spread return paths over the gap between time columns, including links
  // to different trunks on the same date.
  for (const group of returns.values()) {
    group.sort((a,b)=>Math.abs(a.y-a.from)-Math.abs(b.y-b.from));
    const step = Math.min(8,22/Math.max(1,group.length-1));
    group.forEach((link,i)=>{ link.offset=gap/2+step*((group.length-1)/2-i); });
  }
  return {main, lanes, parents, top, pitch, height, rail, results, events, days, dayX, scale:extent/span, width:widthEnd+right};
}

// Use the actual column positions, not a uniform scale: one date may occupy several slots.
export function dayBoundaries(graph, range) {
  const slots = new Map(graph.days.map(d => [d.day,d.last]));
  const result = [];
  for (let day=range.from; day<range.to; day=shiftDay(day,1)) {
    result.push(Math.round(((slots.get(day) ?? graph.dayX(day))+graph.dayX(shiftDay(day,1)))/2));
  }
  return result;
}

function insertionTracks(graph, range, e) {
  const bounds = dayBoundaries(graph,range);
  const lanes = [...graph.lanes.values()].filter(t=>!t.feature);
  return `<div class="rl-tracks" data-from="${range.from}" data-bounds="${bounds.join(",")}">
    ${lanes.map(t=>`<button class="rl-add-track" type="button" data-lane="${e(t.code)}"
      aria-label="在${e(t.name || t.code)}添加版本" style="top:${t.y}px;--branch:${t.color}">
      <span aria-hidden="true"><b>+</b><small></small></span></button>`).join("")}
  </div>`;
}

function forkPaths({events,lanes,parents,width,height}) {
  const paths = new Map();
  for (const lane of lanes.values()) if (lane.fork) paths.set(lane,[]);
  for (const event of events) {
    const {lane} = event;
    if (lane.feature) {
      if (!paths.has(lane)) paths.set(lane,[]);
      paths.get(lane).push(event);
    }
  }
  if (!paths.size) return "";
  const lines = [];
  for (const [lane, points] of paths) {
    const source = parents.get(lane.origin);
    const first = points[0], last = points.at(-1);
    const y = lane.y;
    const scheduled = new Map(points.map(p=>[p.n.route,p.x]));
    for (const {route,x:tx,y:ty,outside,offset=75} of lane.targets || []) {
      const start = scheduled.get(route.route) ?? lane.x;
      const sign = tx < start || (tx === start && tx>width-100) ? -1 : 1;
      const dy = Math.sign(ty-y);
      const bend = tx - sign*offset;
      const end = tx - sign*(outside ? 6 : 17);
      const d = outside ? `M${start} ${y} H${end}`
        : `M${start} ${y} H${bend-sign*18} Q${bend} ${y} ${bend} ${y+dy*18} V${ty-dy*20} Q${bend} ${ty} ${bend+sign*20} ${ty} H${end}`;
      const tip = outside
        ? `M${end-sign*9} ${ty-5} L${end} ${ty} L${end-sign*9} ${ty+5}`
        : `M${bend-4} ${ty-dy*39} l4 ${dy*8} l4 ${-dy*8}`;
      lines.push(`<g data-return="${route.route}" data-owner="${route.feature}" stroke="${lane.color}">
        <path d="${d}"${route.merged ? "" : ' stroke-dasharray="6 5"'}/>
        <path d="${tip}" stroke-linejoin="round"/></g>`);
    }
    if (lane.fork) {
      const {x, lane:parent} = source;
      const sy = parent.y;
      const rail = x+Math.max(43,74-(y-sy)/8);
      const stem = `M${x} ${sy} C${rail} ${sy} ${rail} ${sy} ${rail} ${sy+28} V${y-20} Q${rail} ${y} ${rail+20} ${y} H${lane.x}`;
      lines.push(`<path d="${stem}" stroke="${lane.color}" data-fork="${lane.fork.feature}"/>`);
      for (const point of points) {
        lines.push(`<path d="M${lane.x} ${y} H${point.x}" data-owner="${lane.fork.feature}" stroke="${lane.color}"/>`);
      }
      continue;
    }
    let d;
    if (source && source.lane.code === lane.origin_trunk) {
      // Leave the source towards the gap between date columns. The dogleg
      // keeps even same-day forks clear of the version and date labels.
      const left = last.x < source.x || (first.x === source.x && last.x === source.x && source.x > width-155);
      const end = left ? last.x : first.x;
      const sign = left ? -1 : 1;
      const x = source.x, sy = source.lane.y;
      const rail = x + sign * 75;
      const bend = sign * 28;
      d = `M${x} ${sy} C${rail} ${sy} ${rail} ${sy} ${rail} ${sy+30}`
        + ` V${y-28} Q${rail} ${y} ${rail+(end===x ? -bend : bend)} ${y} H${end}`;
    } else {
      // No visible source: a short dashed continuation, not a made-up connection.
      const right = first.n.origin_stamp > last.n.stamp;
      const x = right ? last.x : first.x;
      d = `M${x+(right ? 60 : -60)} ${y} H${x}`;
    }
    lines.push(`<path d="${d}" stroke="${lane.color}"${source ? "" : ' stroke-dasharray="5 4"'}/>`);
    if (last.x !== first.x) lines.push(`<path d="M${first.x} ${y} H${last.x}" stroke="${lane.color}"/>`);
  }
  return `<svg class="rl-forks" width="${width}" height="${height}" fill="none" stroke-width="2.5" stroke-linecap="round">${lines.join("")}</svg>`;
}

function tracks(graph) {
  const {lanes,days} = graph;
  return `<div class="rl-lines" aria-hidden="true">
    ${days.map(d=>`<i class="rl-date-guide" style="left:${d.x}px"></i>`).join("")}
    ${[...lanes.values()].filter(t=>!t.feature).map(({y,color}) =>
      `<div class="rl-track" style="top:${y}px;--branch:${color}"></div>`).join("")}
    ${forkPaths(graph)}
  </div>`;
}

function mergeLabel(route) {
  if (route.merged) return "已合入 "+shortDate(route.merged);
  return route.plan ? "计划合入 "+shortDate(route.plan) : "待合入";
}

function version({n, x, lane}, selected, e) {
  const branches = n.forkCount ?? n.branches;
  const status = n.status || (n.tested ? "已转测" : n.packed ? "已出包" : "计划中");
  const when = n.test_plan ? "预计转测" : n.tested ? "实际转测" : n.packed ? "实际出包" : "计划出包";
  const count = n.planned || n.actual ? ` · 随包 ${n.actual} / 计划 ${n.planned}` : "";
  const source = n.origin_version ? ` · 拉出自 ${n.origin_trunk} / ${n.origin_version}` : "";
  const day = n.stamp.slice(0,10);
  const hint = n.route ? `特性 ${n.version} · 预计转测 ${day}${source} · 关联 ${n.trunk} / ${n.main_version}`
    : `${n.trunk} · ${n.version} · ${when} ${day} · ${status}${count}`;
  const transfer = shortDate(day);
  const owner = n.route ? `data-highlight="${n.feature}"` : "";
  return `<div class="rl-leaf" ${owner} style="left:${x}px;top:${lane.y}px;--branch:${lane.color}">
    <button class="rl-node" data-node="${n.id}" aria-pressed="${n.id === selected}"
      title="${e(n.route ? hint+" · "+mergeLabel(n) : hint)}" aria-label="${e(hint)}">
      ${n.route
        ? `<small>${e(transfer)}</small><i></i>`
        : `<b>${e(n.version)}</b>`}
    </button>
    ${branches ? `<button class="rl-children" data-branches="${n.id}" aria-haspopup="dialog"
      aria-label="${e(n.trunk+" "+n.version)} 的 ${branches} 个特性分支">${branchIcon}${branches} 个特性</button>` : ""}
  </div>`;
}

function forkNode(lane, e) {
  const {fork:f, targets, x, y, color} = lane;
  const pulled = f.forked_at ? shortDate(f.forked_at) : "待补录";
  const destination = r => r.trunk+" · "+r.main_version;
  const hint = [f.code+" · "+f.name, f.branch, "拉出自 "+lane.origin_trunk+" · "+lane.origin_version+" · "+(f.forked_at?.slice(0,10) || "待补录"),
    ...targets.map(({route:r})=>destination(r)+" · "+mergeLabel(r))].join("\n");
  return `<button class="rl-fork-node" style="left:${x}px;top:${y}px;--branch:${color}" data-feature-id="${f.feature}"
    data-highlight="${f.feature}" data-source="${f.origin}" aria-label="${e(hint)}" title="${e(hint)}">
    <b>拉出 ${e(pulled)}</b><i></i></button>`;
}

function outcome(lane, count, e) {
  const style = `style="top:${lane.y}px;height:${lane.rowHeight}px;--branch:${lane.color}"`;
  if (!lane.feature) return `<div class="rl-total" ${style}>${count ? "拉出 "+count+" 个特性" : ""}</div>`;
  const items = lane.targets.map(({route:r,outside})=>{
    const link = outside && r.target_stamp ? `data-jump="${r.target}" data-stamp="${e(r.target_stamp.slice(0,10))}"` : `data-trace="${r.route}"`;
    const name = r.trunk+" · "+r.main_version+(outside ? " ↗" : "");
    const date = r.merged || r.plan;
    return `<button class="rl-target" data-highlight="${-lane.code}" ${link} title="${e(name+" · "+mergeLabel(r))}">
      <b>${e(name)}</b><span class="${r.merged?"rl-merged":"rl-pending"}">${r.merged?"已合入":r.plan?"计划合入":"待合入"}</span>
      <time>${date ? e(shortDate(date)) : "待定"}</time></button>`;
  }).join("");
  return `<div class="rl-targets" ${style}>${items || "<small>未设目标</small>"}</div>`;
}

export function timeline(data, selected, range, now, e, width=1200, writable=false) {
  if (!data.nodes.length) {
    const jump = (day, text) => day ? `<button data-locate="${e(day)}">${text} · ${e(day)}</button>` : "";
    return `<div class="rl-empty">当前时段暂无版本
      ${jump(data.previous,"上一版")}${jump(data.next,"下一版")}
      ${writable ? '<button data-preset>＋ 预设版本</button>' : ""}</div>`;
  }
  const graph = layout(data,range,width);
  const {lanes, days, events} = graph;
  const badges = [...lanes.values()].map(({code,name,color,y,feature,fork,origin_trunk,origin_version}) => {
    const title = feature ? "特性 · "+(fork ? fork.name+" · " : "")+name : name && code!==name ? code+" · "+name : code;
    const source = origin_version ? `来自 ${origin_trunk} · ${origin_version}` : "";
    const meta = `class="rl-branch" style="top:${y}px;--branch:${color};height:${lanes.get(code).rowHeight}px" title="${e(source ? title+" · "+source : title)}"`;
    if (!feature) return `<div ${meta}>${branchIcon}<b>${e(title)}</b></div>`;
    return `<button ${meta} data-feature-id="${-code}" data-highlight="${-code}">
      <i></i><span><b>${e(fork?.name || name)}</b>
      <em>${e([fork?.code,source].filter(Boolean).join(" · "))}</em></span></button>`;
  }).join("");
  const counts = new Map();
  for (const lane of lanes.values()) if (lane.feature) counts.set(lane.origin_trunk, (counts.get(lane.origin_trunk) || 0)+1);
  const outcomes = graph.results ? `<div class="rl-outcomes"><strong>合入目标<span>合入日期</span></strong>
    ${[...lanes.values()].map(l=>outcome(l,counts.get(l.code),e)).join("")}</div>` : "";
  const forks = [...lanes.values()].filter(l=>l.fork).map(l=>forkNode(l,e)).join("");
  const dates = days.map(({day,x}) =>
    `<time class="rl-day" datetime="${e(day)}" style="left:${x}px">${e(shortDate(day))}</time>`).join("");
  const nowX = graph.dayX(now);
  const near = days.some(d=>Math.abs(d.x-nowX)<66);
  const here = now>=range.from && now<=range.to
    ? `<time class="rl-day rl-now" datetime="${now}" style="left:${nowX}px" title="今天 · ${shortDate(now)}">${near ? "" : "今天"}</time>` : "";
  return `<div class="rl-canvas" data-scale="${graph.scale}"
    style="width:${graph.width}px;height:${graph.height}px;--height:${graph.height}px;--pitch:${graph.pitch}px;--rail:${graph.rail}px;--results:${graph.results}px">
    <div class="rl-date-axis"><div class="rl-motion">${dates}${here}</div></div>
    <div class="rl-clip"><div class="rl-motion">${tracks(graph)}
      ${here ? `<i class="rl-today-guide" style="left:${nowX}px"></i>` : ""}
      ${writable ? insertionTracks(graph,range,e) : ""}${events.map(item=>version(item,selected,e)).join("")}${forks}</div></div>
    <div class="rl-names"><strong>主干 / 特性分支</strong>${badges}</div>${outcomes}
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
    if (Math.abs(view.scrollLeft-boundary)<1) move(direction*7);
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
