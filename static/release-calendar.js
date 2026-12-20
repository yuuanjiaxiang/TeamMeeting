import { planSource } from "./release-trunks.js?v=20261220-calendar";

// Dates are local calendar days. Use UTC only for weekday and month length arithmetic.
const weekdays = "一二三四五六日";
const presets = ["转测", "特性数据结束", "需求冻结", "开发完成", "代码冻结", "验收", "发布"];
const shortLabels = new Map([["特性数据结束","数据"],["需求冻结","需求"],["开发完成","开发"],["代码冻结","冻结"]]);
const pad = value => String(value).padStart(2,"0");
const weekday = day => (new Date(day+"T00:00Z").getUTCDay()+6)%7;
const tone = item => item.transfer ? "transfer" : "stage";
const caption = item => [item.time, item.label, item.version, item.detail].filter(Boolean).join(" · ");

export function releaseTabs(annual) {
  return `<div class="rl-tabs" role="group" aria-label="版本视图">
    <button data-timeline aria-pressed="${!annual}"><svg viewBox="0 0 20 20" aria-hidden="true">
      <circle cx="5" cy="4" r="2"/><circle cx="5" cy="16" r="2"/><circle cx="15" cy="6" r="2"/>
      <path d="M5 6v8M15 8c0 5-10 1-10 6"/></svg>转测排期</button>
    <button data-annual aria-pressed="${annual}"><svg viewBox="0 0 20 20" aria-hidden="true">
      <rect x="2" y="4" width="16" height="14" rx="2"/><path d="M6 2v4m8-4v4M2 9h16M6 13h2m3 0h2"/></svg>版本日历</button>
  </div>`;
}

export function calendarDays(data) {
  const days = new Map();
  function add(day,item) {
    if (day.slice(0,4)!==data.year) return;
    if (!days.has(day)) days.set(day,[]);
    days.get(day).push(item);
  }
  // Show both dates if an actual transfer moved. Keep a single row if it happened on plan day.
  for (const n of data.nodes) {
    const plan = n.test_plan?.slice(0,10), actual = n.tested?.slice(0,10);
    const base = {transfer:true, node:n.id, target:plan || actual, version:n.trunk+" · "+n.version};
    if (plan && plan!==actual) {
      add(plan,{...base, time:n.test_plan.slice(11), label:"主干预计转测",detail:planSource(data.trunks,n)});
    }
    if (actual) {
      const detail = actual===plan && n.test_plan!==n.tested ? "原定 "+n.test_plan.slice(11) : "";
      add(actual,{...base, time:n.tested.slice(11), label:"主干实际转测", detail});
    }
  }
  for (const f of data.feature_plans) {
    const day = f.stamp.slice(0,10);
    add(day,{transfer:true, node:-f.route, target:day, version:f.version, label:"特性预计转测",
      time:f.stamp.slice(11), detail:`${f.branch} → ${f.trunk} · ${f.main_version}`});
  }
  for (const item of data.milestones) {
    add(item.day,{...item,transfer:item.label.includes("转测")});
  }
  for (const items of days.values()) items.sort((a,b)=>a.time.localeCompare(b.time));
  return days;
}

function dayCell(day, items, now, e) {
  const transfer = items.some(item=>item.transfer);
  const number = Number(day.slice(8));
  const description = items.length ? "，"+items.slice(0,3).map(caption).join("，")+(items.length>3 ? `等 ${items.length} 项` : "") : "";
  const label = items[0]?.label;
  const short = transfer ? "转测" : shortLabels.get(label) || Array.from(label || "").slice(0,2).join("");
  return `<button data-cal-day="${day}" aria-label="${e(day+description)}"
    ${day===now ? 'aria-current="date"' : ""} class="rl-cal-day${transfer ? " transfer" : label ? " stage" : ""}${items.length>1?" multiple":""}">
    ${number}${short ? `<span>${e(short)}</span>` : ""}</button>`;
}

function monthTable(year, month, days, now, e) {
  const prefix = year+"-"+pad(month);
  const first = weekday(prefix+"-01");
  const count = new Date(Date.UTC(+year,month,0)).getUTCDate();
  let rows = "", transfers = 0, stages = 0;
  for (let week=0; week<6; week++) {
    rows += "<tr>";
    for (let i=0; i<7; i++) {
      const number = week*7+i+1-first;
      if (number<1 || number>count) { rows+="<td></td>"; continue; }
      const day = prefix+"-"+pad(number), items = days.get(day) || [];
      if (items.some(item=>item.transfer)) transfers++;
      stages += items.filter(item=>!item.transfer).length;
      rows += "<td>"+dayCell(day,items,now,e)+"</td>";
    }
    rows += "</tr>";
  }
  const current = now.startsWith(prefix);
  return `<section class="rl-month${current?" current":""}">
    <div class="rl-month-head"><h3>${month} 月</h3>${current?'<b>本月</b>':""}
      <small>${[transfers && transfers+" 天转测",stages && stages+" 项节点"].filter(Boolean).join(" · ")}</small></div>
    <table aria-label="${year} 年 ${month} 月"><thead><tr>${[...weekdays].map(w=>`<th scope="col">${w}</th>`).join("")}</tr></thead>
      <tbody>${rows}</tbody></table></section>`;
}

export function yearView(year, days, now, e, writable, teamControls="") {
  const transfers = [...days.values()].filter(list=>list.some(item=>item.transfer)).length;
  return `<header class="rl-bar">${releaseTabs(true)}${teamControls}
    <div class="rl-year-select">
      <button aria-label="上一年" data-year="${year-1}" ${year<=1900?"disabled":""}>‹</button>
      <h2 aria-live="polite">${year} 年</h2>
      <button aria-label="下一年" data-year="${year+1}" ${year>=9999?"disabled":""}>›</button>
      <button data-year="${now.slice(0,4)}">今年</button>
    </div>
    <div class="rl-legend"><span class="transfer">转测 ${transfers} 天</span><span class="stage">流程节点</span>
      <span>今天</span></div>
    <small>${writable?"点击日期添加标记":"点击日期查看详情"}</small>
  </header>
  <div class="rl-year-grid">${Array.from({length:12},(_,m)=>monthTable(year,m+1,days,now,e)).join("")}</div>
  <div class="rl-day-tip" hidden></div>`;
}

// Keep the preview inside the viewport even for the bottom row of December.
export function previewDay(root, button, days, e) {
  const tip = root.querySelector(".rl-day-tip");
  if (!tip) return;
  const day = button?.dataset.calDay, items = days?.get(day);
  tip.hidden = !items;
  if (!items) return;
  tip.innerHTML = `<strong>${day} · 周${weekdays[weekday(day)]}</strong>
    ${items.slice(0,4).map(item=>`<p class="${tone(item)}">${e(caption(item))}</p>`).join("")}
    ${items.length>4 ? `<small>点击查看全部 ${items.length} 项</small>` : ""}`;
  const rect = button.getBoundingClientRect();
  tip.style.left = Math.max(8,Math.min(innerWidth-tip.offsetWidth-12,rect.left+(rect.width-tip.offsetWidth)/2))+"px";
  tip.style.top = (rect.top > tip.offsetHeight+12 ? rect.top-tip.offsetHeight-7 : rect.bottom+7)+"px";
}

function dayEntry(item, rights, e) {
  const actions = item.node
    ? `<button class="rl-link" data-jump="${item.node}" data-stamp="${item.target}">查看排期</button>`
    : `${rights.edit ? `<button class="rl-link" data-edit-mark="${item.id}">编辑</button>` : ""}
       ${rights.remove ? `<button class="rl-link" data-delete-mark="${item.id}">删除</button>` : ""}`;
  return `<div class="rl-day-entry">
    <time>${e(item.time || "全天")}</time>
    <div><b class="${tone(item)}">${e(item.label)}</b> ${e(item.version)}
      ${item.detail || item.note ? `<small>${e(item.detail || item.note)}</small>` : ""}</div>
    <div class="rl-wrap">${actions}</div></div>`;
}

function markForm(day, item, milestones, e) {
  const labels = [...new Set(milestones.map(m=>m.label))].filter(l=>!presets.includes(l));
  return `<form data-op="milestone" class="rl-mark" ${item ? `data-id="${item.id}"` : ""}>
    <h3>${item?"编辑标记":"添加标记"}</h3>
    <div class="rl-presets">${presets.map(l=>`<button type="button" data-label="${l}">${l}</button>`).join("")}</div>
    <div class="rl-wrap"><label>标签<input name="label" list="rl-labels" required maxlength="32" pattern=".*\\S.*"
      placeholder="选择上方节点或输入自定义标签" value="${e(item?.label || "")}"></label>
      <datalist id="rl-labels">${labels.map(l=>`<option value="${e(l)}"></option>`).join("")}</datalist>
      <label>版本号（选填）<input name="version" maxlength="160" placeholder="例如 V1.2-F01" value="${e(item?.version || "")}"></label></div>
    <div class="rl-wrap"><label>日期<input name="day" type="date" required min="1900-01-01" max="9999-12-31" value="${day}"></label>
      <label>时间（留空为全天）<input name="time" type="time" value="${e(item?.time || "")}"></label></div>
    <label>备注（选填）<input name="note" maxlength="300" placeholder="补充交付范围、负责人等" value="${e(item?.note || "")}"></label>
    <footer class="rl-row"><small>手动标记只显示在日历中</small>
      <div class="rl-wrap"><button type="button" ${item ? `data-cal-day="${day}"` : "data-close"}>取消</button>
      <button type="submit" class="rl-primary">保存标记</button></div></footer>
  </form>`;
}

export function dayDialog(day, data, rights, e, item) {
  const items = data.days.get(day) || [];
  const title = `${day.slice(0,4)} 年 ${Number(day.slice(5,7))} 月 ${Number(day.slice(8))} 日 · 周${weekdays[weekday(day)]}`;
  const list = `<div class="rl-row"><h3>当天安排 · ${items.length} 项</h3>
      ${rights.preset ? `<button data-calendar-preset="${day}">＋ 预设版本</button>` : ""}</div>
    ${items.length ? `<div class="rl-day-list">${items.map(entry=>dayEntry(entry,rights,e)).join("")}</div>`
      : "<small>当天暂无转测或流程节点</small>"}`;
  const form = item || rights.create ? markForm(day,item,data.milestones,e) : "";
  return {title, content:(item ? "" : list)+form};
}
