// Calendar days are local to the team. Arithmetic uses UTC so a DST change never shifts a row.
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

const colors = ["#4059d0", "#07816f", "#9954b8", "#b96522", "#087a9c", "#b3426d"];
const weekdays = "日一二三四五六";
const shortDate = day => day.slice(5).replace("-","/");

function fork(count) {
  // One common root for the view. No dependency between parallel product branches.
  const paths = Array.from({length:count}, (_,i) => {
    const x = (i+.5)*100/count;
    return `<path d="M50 0 V5 C50 21 ${x} 9 ${x} 34" vector-effect="non-scaling-stroke"/>`;
  });
  return `<svg viewBox="0 0 100 34" preserveAspectRatio="none" aria-hidden="true">${paths.join("")}</svg>`;
}

function version(n, selected, e) {
  const status = n.status || (n.tested ? "已转测" : n.packed ? "已出包" : "计划中");
  const when = n.test_plan ? "预计转测" : n.tested ? "实际转测" : n.packed ? "实际出包" : "计划出包";
  const stamp = n.stamp.slice(11,16);
  const count = n.planned || n.actual ? `<small>随包 ${n.actual} / 计划 ${n.planned}</small>` : "";
  const time = n.test_plan ? "预计" : when;
  const hint = `${n.trunk} · ${n.version} · ${when} ${n.stamp}`;
  return `<div class="rl-leaf">
    <button class="rl-node" data-node="${n.id}" aria-pressed="${n.id === selected}" title="${e(hint)}"
      aria-label="${e(hint)}，${e(status)}">
      <b>${e(n.version)}</b><span class="rl-state ${n.tested ? "tested" : n.packed ? "packed" : ""}">${e(status)}</span>
      <small>${e(time)} ${stamp==="00:00" ? shortDate(n.stamp.slice(0,10)) : e(stamp)}</small>${count}
    </button>
    ${n.branches ? `<button class="rl-children" data-branches="${n.id}" aria-expanded="false">${n.branches} 个特性分支</button>
      <div class="rl-twigs" hidden></div>` : ""}
  </div>`;
}

export function timeline(data, selected, range, now, e) {
  const groups = new Map();
  const active = new Set();
  for (const n of data.nodes) {
    const day = n.stamp.slice(0,10);
    active.add(n.trunk);
    if (!groups.has(day)) groups.set(day,new Map());
    const row = groups.get(day);
    if (!row.has(n.trunk)) row.set(n.trunk,[]);
    row.get(n.trunk).push(n);
  }
  if (!groups.size) {
    const jump = (day, text) => day ? `<button data-locate="${day}">${text} · ${day}</button>` : "";
    return `<div class="rl-empty">当前时段暂无版本
      ${jump(data.previous,"上一版")}${jump(data.next,"下一版")}</div>`;
  }
  if (now >= range.from && now <= range.to && !groups.has(now)) groups.set(now,new Map());
  const columns = new Map();
  for (const [i,t] of data.trunks.entries()) {
    if (active.has(t.code)) columns.set(t.code,{...t, col:columns.size+2, color:colors[i%colors.length]});
  }
  const heads = [], stems = [];
  for (const {code,name,col,color} of columns.values()) {
    const title = code===name ? code : code+" · "+name;
    heads.push(`<div class="rl-branch" style="grid-column:${col};--branch:${color}" title="${e(title)}"><b>${e(title)}</b></div>`);
    stems.push(`<i class="rl-stem" aria-hidden="true" style="grid-column:${col};--branch:${color}"></i>`);
  }
  const dayRows = [...groups.keys()].sort().map((day, i) => {
    const row = groups.get(day);
    const here = day===now;
    const cells = [...row].map(([trunk,list]) => {
      const {col,color} = columns.get(trunk);
      return `<div class="rl-events" style="grid-column:${col};grid-row:${i+1};--branch:${color}">
        ${list.map(n=>version(n,selected,e)).join("")}</div>`;
    });
    const year = range.from.slice(0,4) !== range.to.slice(0,4) ? day.slice(0,4)+" / " : "";
    const marker = here ? (row.size ? "rl-now" : "rl-now rl-gap") : "";
    return `<div class="rl-guide ${marker}" style="grid-row:${i+1}"></div>
      <time datetime="${day}" class="rl-day ${marker}" style="grid-row:${i+1}">
        <b>${shortDate(day)}</b><small>${here?"今天":year+"周"+weekdays[new Date(day+"T00:00Z").getUTCDay()]}</small>
      </time>${cells.join("")}`;
  });
  return `<div class="rl-canvas" style="--lanes:${columns.size}">
    <div class="rl-head"><div class="rl-root"><b>版本分支</b>${fork(columns.size)}</div>
      <small class="rl-axis">转测日期 ↓</small>${heads.join("")}</div>
    <div class="rl-days" style="grid-template-rows:repeat(${groups.size},auto)">${stems.join("")}${dayRows.join("")}</div>
  </div>`;
}

// Keep regular vertical page scrolling. Wide trees scroll across branches natively.
export function bindTimeline(view, move) {
  let start, dragged = false, wheel = 0, last = 0;
  const overflow = () => view.scrollWidth > view.clientWidth+1;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  view.addEventListener("keydown", ev => {
    if (!["ArrowLeft","ArrowRight"].includes(ev.key) || ev.altKey || ev.metaKey || ev.ctrlKey) return;
    ev.preventDefault();
    move(ev.key === "ArrowRight" ? 1 : -1);
  });
  view.addEventListener("pointerdown", ev => {
    if (!ev.isPrimary || ev.button !== 0) return;
    dragged = false;
    start = {x:ev.clientX, y:ev.clientY, id:ev.pointerId};
  });
  view.addEventListener("pointermove", ev => {
    if (start?.id !== ev.pointerId || !ev.buttons) return;
    const dx = ev.clientX-start.x;
    if (!dragged) {
      if (Math.abs(dx) < Math.max(10,Math.abs(ev.clientY-start.y))) return;
      view.setPointerCapture(ev.pointerId);
      view.classList.add("dragging");
      dragged = true;
    }
    if (!reduced.matches) view.style.setProperty("--drag",Math.min(52,Math.max(-52,dx*.35))+"px");
  });
  const end = ev => {
    if (start?.id !== ev.pointerId) return;
    const dx = ev.clientX-start.x;
    start = null;
    view.classList.remove("dragging");
    view.style.removeProperty("--drag");
    if (ev.type === "pointerup" && dragged && Math.abs(dx) >= 48) move(dx < 0 ? 1 : -1);
  };
  view.addEventListener("pointercancel",end);
  view.addEventListener("pointerup",end);
  view.addEventListener("click", ev => {
    if (dragged && ev.detail) { ev.preventDefault(); ev.stopPropagation(); }
  },true);
  view.addEventListener("wheel", ev => {
    if (overflow() || ev.ctrlKey || (Math.abs(ev.deltaX)<=Math.abs(ev.deltaY) && !ev.shiftKey)) return;
    ev.preventDefault();
    if (ev.timeStamp-last > 180) wheel = 0;
    last = ev.timeStamp;
    if (wheel === null) return;
    wheel += ev.deltaX || ev.deltaY;
    if (Math.abs(wheel) >= 42) {
      move(Math.sign(wheel));
      wheel = null; // Ignore the remainder of the same trackpad gesture.
    }
  }, {passive:false});
}
