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
    if (trunk && code !== trunk) return false;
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

const colors = ["#0883ca", "#8050d6", "#008c7c", "#d77724", "#4157d5", "#c34379"];
const shortDate = day => day.slice(5).replace("-","/");
const distance = (a,b) => (Date.parse(b)-Date.parse(a))/86400000;
const branchIcon = `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2">
  <circle cx="6" cy="18" r="2.6"/><circle cx="18" cy="6" r="2.6"/><circle cx="6" cy="6" r="2.6"/>
  <path d="M6 8.5v7M18 8.5c0 6.5-9 1-12 7"/></svg>`;

// Calendar nodes keep their positive package IDs. Negative IDs only identify
// feature deliveries in the view and must never be sent to the package API.
export function withFeaturePlans(data) {
  if (!data.feature_plans?.length) return data;
  const lanes = new Map();
  const features = data.feature_plans.map(plan => {
    lanes.set(plan.feature,{code:-plan.feature, name:plan.branch, feature:true});
    return {...plan, id:-plan.route, lane:-plan.feature, test_plan:plan.stamp};
  });
  return {...data, trunks:[...data.trunks,...lanes.values()], nodes:[...data.nodes,...features]};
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
  const trunks = data.trunks.filter(t => active.has(t.code));
  const primary = trunks.filter(t=>!t.feature);
  const main = primary.length === 1 ? primary[0] :
    primary.find(t => /^(main|master|主线|主干)$/i.test(t.code) || /^(主线|主干)$/.test(t.name));
  const others = trunks.filter(t => t !== main);
  const features = data.nodes.some(n => n.branches);
  const pitch = features ? 110 : 98;
  const top = features ? 90 : 65;
  const mid = top + Math.ceil(others.length/2)*pitch;
  const height = mid + Math.floor(others.length/2)*pitch + 76;
  const lanes = new Map();
  if (main) lanes.set(main.code,{...main, y:mid, color:"#4969b9"});
  others.forEach((t,i) => {
    const offset = (i%2 ? 1 : -1)*(1+Math.floor(i/2));
    lanes.set(t.code,{...t, y:mid+offset*pitch, color:colors[i%colors.length]});
  });

  const span = Math.max(1,distance(range.from,range.to));
  const left = others.length ? 300 : 210, right = others.length ? 180 : 86;
  const space = Math.max(260, width-left-right);
  const scale = space/span;
  const gap = 150;
  const days = [], events = [];
  let slots = 0;
  for (const day of [...dates.keys()].sort()) {
    const groups = [...dates.get(day).values()];
    const count = Math.max(...groups.map(builds=>builds.length));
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
      builds.forEach((n,i) => events.push({n, x:x+i*gap, lane:lanes.get(n.lane ?? n.trunk)}));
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
  return {main, lanes, mid, top, pitch, height, events, days, dayX, scale:extent/span, width:left+extent+right};
}

function tracks(graph) {
  const {mid, width, lanes} = graph;
  const paths = [], defs = [];
  for (const [i,{y,color}] of [...lanes.values()].entries()) {
    if (y === mid) continue;
    const tone = y < mid ? "#30c6ef" : "#ba92ff";
    const id = "rl-curve-"+i;
    const light = i < (graph.main ? 3 : 2) ? tone : color;
    defs.push(`<linearGradient id="${id}"><stop stop-color="${color}"/>
      <stop offset=".32" stop-color="${light}"/><stop offset=".69" stop-color="${light}"/>
      <stop offset="1" stop-color="${color}"/></linearGradient>`);
    const depth = Math.abs(y-mid);
    const bend = Math.max(64,145-depth*.2);
    const edge = width-46;
    paths.push(`<path d="M158 ${mid} C${158+bend*.62} ${mid} ${158+bend*.38} ${y} ${158+bend} ${y}
      H${edge-bend} C${edge-bend*.38} ${y} ${edge-bend*.62} ${mid} ${edge} ${mid}" stroke="url(#${id})"/>`);
  }
  return `<svg class="rl-lines" width="${width}" height="${graph.height}" aria-hidden="true">
    <defs>${defs.join("")}</defs>${paths.join("")}
    <path d="M42 ${mid} H${width-26}" stroke="#9bb2de"/>
    ${paths.length ? `<circle cx="158" cy="${mid}" r="8" fill="#7b98d0"/>
      <circle cx="${width-46}" cy="${mid}" r="8" fill="#16aa91"/>` : ""}
  </svg>`;
}

function version({n, x, lane}, selected, e) {
  const status = n.status || (n.tested ? "已转测" : n.packed ? "已出包" : "计划中");
  const when = n.test_plan ? "预计转测" : n.tested ? "实际转测" : n.packed ? "实际出包" : "计划出包";
  const count = n.planned || n.actual ? ` · 随包 ${n.actual} / 计划 ${n.planned}` : "";
  const hint = n.route ? `特性 ${n.version} · 预计转测 ${n.stamp} · 关联 ${n.trunk} / ${n.main_version}`
    : `${n.trunk} · ${n.version} · ${when} ${n.stamp} · ${status}${count}`;
  return `<div class="rl-leaf" style="left:${x}px;top:${lane.y}px;--branch:${lane.color}">
    <button class="rl-node" data-node="${n.id}" aria-pressed="${n.id === selected}"
      title="${e(hint)}" aria-label="${e(hint)}">
      <i aria-hidden="true"></i><b>${e(n.version)}</b>
      <small>${e(shortDate(n.stamp.slice(0,10)))} · ${e(n.stamp.slice(11,16))}</small>
    </button>
    ${n.branches ? `<button class="rl-children" data-branches="${n.id}" aria-haspopup="dialog"
      aria-label="${e(n.trunk+" "+n.version)} 的 ${n.branches} 个特性分支">${branchIcon}${n.branches} 个特性分支</button>` : ""}
  </div>`;
}

export function timeline(data, selected, range, now, e, width=1200) {
  if (!data.nodes.length) {
    const jump = (day, text) => day ? `<button data-locate="${e(day)}">${text} · ${e(day)}</button>` : "";
    return `<div class="rl-empty">当前时段暂无版本
      ${jump(data.previous,"上一版")}${jump(data.next,"下一版")}</div>`;
  }
  const graph = layout(data,range,width);
  const {mid, lanes, days, events, main} = graph;
  const badges = [...lanes.values()].map(({code,name,color,y,feature}) => {
    const title = feature ? "特性 · "+name : name && code!==name ? code+" · "+name : code;
    return `<div class="rl-branch" style="top:${y}px;--branch:${color}" title="${e(title)}">${branchIcon}<b>${e(feature ? name : title)}</b></div>`;
  });
  // Independent product branches share a time axis. Do not infer a parent or a merge.
  const dates = main ? "" : days.map(({day,x}) =>
    `<time class="rl-day" datetime="${e(day)}" style="left:${x}px;top:${mid}px">${e(shortDate(day))}</time>`).join("");
  const here = now>=range.from && now<=range.to
    ? `<time class="rl-day rl-now" datetime="${now}" style="left:${graph.dayX(now)}px">今天 · ${shortDate(now)}</time>` : "";
  return `<div class="rl-canvas" data-scale="${graph.scale}"
    style="width:${graph.width}px;height:${graph.height}px;--height:${graph.height}px;--first:${graph.top}px;--pitch:${graph.pitch}px">
    <div class="rl-clip"><div class="rl-motion">${here}${tracks(graph)}${dates}${events.map(item=>version(item,selected,e)).join("")}</div></div>
    <div class="rl-names">${badges.join("")}${main ? "" : `<small style="top:${mid}px">转测日期 →</small>`}</div>
  </div>`;
}

// A drag first travels across crowded releases. Beyond either edge, move the
// calendar by the remaining distance. Only request data when the gesture ends.
export function bindTimeline(view, move, resize) {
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
  view.addEventListener("click", ev => {
    if (dragged && ev.detail) { ev.preventDefault(); ev.stopPropagation(); }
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
