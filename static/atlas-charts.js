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

const colors=["#2456b7","#a33270","#027865","#ac5100","#6541b3","#216f8b"];

export function growth(rows, axes) {
  if (!rows.length) return '<p class="at-empty">尚无能力评估快照</p>';
  const seq=[...rows].reverse(),latest=seq.at(-1),start=Date.parse(seq[0].day),end=Date.parse(latest.day);
  const x=seq.map(r=>end===start?226:40+372*(Date.parse(r.day)-start)/(end-start));
  const y=level=>16+(5-level)*32;
  let lastLabel=-Infinity;
  const dates=seq.map((r,i)=>{
    if(i!==seq.length-1 && (x[i]-lastLabel<72 || x.at(-1)-x[i]<72))return "";
    lastLabel=x[i];
    return `<text x="${x[i]}" text-anchor="middle" y="167">${r.day}</text>`;
  }).join("");
  // Share a segment's stroke between tied series without offsetting their actual scores.
  const tracks=axes.map((label,k)=>{
    const parts=seq.map(({levels},i)=>{
      const tied=levels.flatMap((level,j)=>level===levels[k]?[j]:[]);
      const dot=`<circle cx="${x[i]}" cy="${y(levels[k])}" r="4" pathLength="${tied.length}"
        ${tied.length>1?`stroke-dasharray="1 ${tied.length-1}" stroke-dashoffset="-${tied.indexOf(k)}"`:""}/>`;
      if(!i)return dot;
      const prev=seq[i-1].levels,same=tied.filter(j=>prev[j]===prev[k]);
      const dash=same.length>1?`stroke-dasharray="6 ${6*(same.length-1)}" stroke-dashoffset="-${6*same.indexOf(k)}"`:"";
      return `<path d="M${x[i-1]} ${y(prev[k])}L${x[i]} ${y(levels[k])}" ${dash}/>${dot}`;
    });
    return `<g class="at-track" stroke="${colors[k]}"><title>${label}</title>${parts.join("")}</g>`;
  }).join("");
  const bands=seq.map((r,i)=>{
    const left=i?(x[i-1]+x[i])/2:24,right=i+1<x.length?(x[i]+x[i+1])/2:430;
    return `<rect x="${left}" y="4" width="${right-left}" height="170" fill="transparent"
      data-sample="${i}" data-x="${x[i]}" data-date="${r.day}" data-levels="${r.levels.join(",")}"/>`;
  }).join("");
  return `<div class="at-growth" ${seq.length>1?`role="slider" tabindex="0" aria-label="评估日期" aria-valuemin="1" aria-valuemax="${seq.length}" aria-valuenow="${seq.length}" aria-valuetext="${latest.day}"`:""}>
    <svg class="at-curve" viewBox="0 0 450 176" role="img" aria-label="六项能力历次评估，满分五级">
      ${[1,2,3,4,5].map(v=>`<path class="at-gridline" d="M24 ${y(v)}H430"/><text x="6" y="${y(v)+4}">${v}</text>`).join("")}
      ${dates}<path class="at-cursor" d="M0 6V151" transform="translate(${x.at(-1)} 0)"/>
      ${tracks}${bands}
    </svg></div><div class="at-legend">${axes.map((label,k)=>
    `<button type="button" aria-pressed="false" style="--series:${colors[k]}">${label}<b>${latest.levels[k]} 级</b></button>`).join("")}</div>`;
}

export function bindGrowth(container) {
  const chart=container.querySelector(".at-growth");
  if(!chart)return;
  const tracks=chart.querySelectorAll(".at-track"),buttons=container.querySelectorAll(".at-legend button");
  let pinned=-1;
  function emphasize(index){
    tracks.forEach((track,i)=>{
      track.classList.toggle("muted",index!==-1 && i!==index);
      track.classList.toggle("highlight",i===index);
    });
  }
  buttons.forEach((btn,i)=>{
    btn.onpointerenter=()=>emphasize(i);
    btn.onpointerleave=()=>emphasize(pinned);
    btn.onclick=()=>{
      pinned=pinned===i?-1:i;
      buttons.forEach((b,j)=>b.setAttribute("aria-pressed",String(j===pinned)));
      emphasize(pinned);
    };
  });
  const days=chart.querySelectorAll("[data-sample]");
  if(days.length<2)return;
  let current=days.length-1;
  function select(i){
    if(i===current || i<0 || i>=days.length)return;
    current=i;
    const day=days[i].dataset;
    chart.querySelector(".at-cursor").setAttribute("transform",`translate(${day.x} 0)`);
    chart.setAttribute("aria-valuenow",i+1);
    chart.setAttribute("aria-valuetext",day.date);
    container.querySelector("[data-growth-date]").textContent=day.date;
    const levels=day.levels.split(",");
    buttons.forEach((b,j)=>b.querySelector("b").textContent=levels[j]+" 级");
  }
  chart.onpointerover=chart.onclick=ev=>{
    if(ev.target.hasAttribute("data-sample"))select(Number(ev.target.dataset.sample));
  };
  chart.onkeydown=ev=>{
    const next={ArrowRight:current+1,ArrowUp:current+1,ArrowLeft:current-1,ArrowDown:current-1,Home:0,End:days.length-1}[ev.key];
    if(typeof next==="number"){ev.preventDefault();select(next);}
  };
}

export function climateBars(months, sources) {
  const labels={activity:"团队活动",thanks:"Thank You",moments:"团队时刻"}, keys=Object.keys(labels).filter(k=>sources[k]);
  const max=Math.max(1,...Object.values(months).flatMap(v=>keys.map(k=>v[k])));
  return `<div class="at-bars" role="img" aria-label="近六个月团队氛围事件数">${Object.entries(months).map(([m,counts])=>
    `<div class="at-bar-group"><div>${keys.map(k=>`<i class="at-bar at-${k}" style="--h:${Math.round(100*counts[k]/max)}%" title="${m} ${labels[k]}：${counts[k]}"><b>${counts[k]||""}</b></i>`).join("")}</div><small>${m.slice(5)} 月</small></div>`).join("")}</div>
    <div class="at-key">${keys.map(k=>`<span class="at-${k}">${labels[k]}</span>`).join("")}</div>`;
}
