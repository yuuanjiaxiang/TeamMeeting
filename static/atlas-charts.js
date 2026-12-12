const center = [150,116];
function point(i, radius) {
  const angle = i * Math.PI / 3 - Math.PI / 2;
  return [center[0]+radius*Math.cos(angle),center[1]+radius*Math.sin(angle)].map(v=>Math.round(v*10)/10);
}
function polygon(values, radius=14) { return values.map((v,i)=>point(i,v*radius).join(",")).join(" "); }

export function radar(axes, series) {
  const layers = [1,2,3,4,5].map(v=>`<polygon points="${polygon(Array(6).fill(v))}" class="at-gridline"/>`).join("");
  return `<svg class="at-radar" viewBox="0 0 300 232" role="img" aria-label="六项能力对照，满分五级">
    ${layers}${axes.map((s,i)=>{const [x,y]=point(i,70),[lx,ly]=point(i,95);
    return `<path class="at-gridline" d="M150 116L${x} ${y}"/><text x="${lx}" y="${ly+4}" text-anchor="middle">${s}</text>`;}).join("")}
    ${series.filter(s=>s.values).map(s=>`<polygon class="at-shape ${s.cls}" points="${polygon(s.values)}"><title>${s.label}：${s.values.join(" / ")}</title></polygon>`).join("")}</svg>
    <div class="at-key">${series.filter(s=>s.values).map(s=>`<span class="${s.cls}">${s.label}</span>`).join("")}</div>`;
}

export function growth(rows, axis, axes) {
  if (!rows.length) return '<p class="at-empty">尚无能力评估快照</p>';
  const seq = [...rows].reverse(), start=Date.parse(seq[0].day),end=Date.parse(seq.at(-1).day);
  const coords=seq.map(row=>[end===start?165:35+260*(Date.parse(row.day)-start)/(end-start),116-22*(row.levels[axis]-1)]);
  return `<svg class="at-curve" viewBox="0 0 328 153" role="img" aria-label="${axes[axis]}历次评估">
    ${[1,2,3,4,5].map((v)=>`<path class="at-gridline" d="M32 ${138-22*v}h270"/><text x="15" y="${142-22*v}">${v}</text>`).join("")}
    <polyline points="${coords.map(p=>p.join(",")).join(" ")}"/><g>${coords.map(([x,y],i)=>`<circle cx="${x}" cy="${y}" r="4"><title>${seq[i].day} · ${seq[i].levels[axis]} 级</title></circle>`).join("")}</g>
    <text x="32" y="142">${seq[0].day}</text>${seq.length>1?`<text x="301" text-anchor="end" y="142">${seq.at(-1).day}</text>`:""}</svg>`;
}

export function climateBars(months, sources) {
  const labels={activity:"团队活动",thanks:"Thank You",moments:"团队时刻"}, keys=Object.keys(labels).filter(k=>sources[k]);
  const max=Math.max(1,...Object.values(months).flatMap(v=>keys.map(k=>v[k])));
  return `<div class="at-bars" role="img" aria-label="近六个月团队氛围事件数">${Object.entries(months).map(([m,counts])=>
    `<div class="at-bar-group"><div>${keys.map(k=>`<i class="at-bar at-${k}" style="--h:${Math.round(100*counts[k]/max)}%" title="${m} ${labels[k]}：${counts[k]}"><b>${counts[k]||""}</b></i>`).join("")}</div><small>${m.slice(5)} 月</small></div>`).join("")}</div>
    <div class="at-key">${keys.map(k=>`<span class="at-${k}">${labels[k]}</span>`).join("")}</div>`;
}
