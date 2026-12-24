import assert from "node:assert/strict";
import { bindTimeline, dayBoundaries, layout, normalizeCalendar, period, shiftDay, timeline, withFeaturePlans } from "../static/release-timeline.js";

const today = "2027-01-01";
const range = period(today, 84);
assert.deepEqual(range, {from:"2026-11-20", to:"2027-02-11"});
for (const days of [28,56,84]) {
  const current = period(today,days);
  assert.equal(period(shiftDay(today,days),days).from,shiftDay(current.to,1));
  assert.equal(period(shiftDay(today,-days),days).to,shiftDay(current.from,-1));
}
assert.equal(shiftDay("2028-02-28",1),"2028-02-29");
const e = s => String(s).replaceAll("<","&lt;").replaceAll('"',"&quot;");
const record = (id,trunk,stamp) => ({id,trunk,stamp,test_plan:stamp,version:"V"+id});
const data = {
  trunks:[{code:"A",name:"<主线>"},{code:"B",name:"外场"},{code:"C",name:"无排期"}],
  nodes:[
    {...record(1,"A","2026-12-29 09:00"),branches:3},
    {...record(2,"A","2027-01-01 10:00"),version:'"><tag>'},
    record(3,"B","2027-01-01 11:00"),record(4,"A","2027-01-01 14:00"),
  ]
};
const html = timeline(data,3,range,today,e);
assert.equal(html.match(/class="rl-branch"/g).length,2);
assert.equal(html.match(/class="rl-track"/g).length,2);
assert.match(html,/class="rl-date-axis"/);
assert.doesNotMatch(html,/rl-curve-|class="rl-lines"[^>]*>\s*<svg/);
assert.equal(html.match(/data-node=/g).length,4);
assert.equal(html.match(/class="rl-day"/g).length,2);
assert.equal(html.match(/class="rl-day rl-now"/g).length,1);
assert.match(html,/data-node="3" aria-pressed="true"/);
assert.match(html,/data-branches="1"/);
assert.match(html,/&lt;主线/);
assert.doesNotMatch(html,/<tag>|无排期|<table|月份|undefined|NaN/);
assert.ok(html.indexOf('data-node="1"')<html.indexOf('data-node="2"'));
assert.ok(html.indexOf('data-node="2"')<html.indexOf('data-node="4"'));
const graph = layout({...data,nodes:[...data.nodes].reverse()},range,1630);
const parallel = {
  trunks:["main","master","C","D"].map(code=>({code,name:code})),
  nodes:["main","master","C","D"].map((code,i)=>record(i+1,code,"2027-01-02 09:00"))
};
const four = layout(parallel,range,1200);
assert.equal(four.main,null);
assert.equal(new Set(four.events.map(item=>item.x)).size,1);
assert.equal(new Set(four.events.map(item=>item.lane.y)).size,4);
const parallelHtml = timeline(parallel,1,range,today,e);
const trackPositions = [...parallelHtml.matchAll(/class="rl-track" style="top:(\d+)px/g)].map(m=>Number(m[1]));
assert.deepEqual(trackPositions,parallel.trunks.map(t=>four.lanes.get(t.code).y));
const filtered = layout({...parallel,nodes:[parallel.nodes[2]]},range,1200);
assert.equal(filtered.lanes.get("C").color,four.lanes.get("C").color);
assert.doesNotMatch(html,/data-lane=/);
const addable = timeline(data,3,range,today,e,1630,true);
assert.equal(addable.match(/data-lane=/g).length,2);
const bounds = dayBoundaries(graph,range);
assert.equal(bounds.length,83);
for (const {n,x} of graph.events) {
  assert.equal(shiftDay(range.from,bounds.filter(edge=>x>=edge).length),n.stamp.slice(0,10));
}
const p = id => graph.events.find(entry=>entry.n.id===id);
assert.ok(p(1).x < p(2).x && p(2).x < p(4).x);
assert.equal(p(2).x,p(3).x);
assert.equal(p(2).x,graph.dayX(today));
assert.equal(p(3).lane.y - p(2).lane.y,graph.pitch);
assert.ok(graph.dayX("2026-12-31") > p(1).x && graph.dayX("2026-12-31") < p(2).x);
assert.ok(graph.dayX("2027-01-02") > p(4).x);
assert.equal(graph.width,1630);

const feature = {route:2, feature:5, target:2, trunk:"A", main_version:"V2", branch:"<feature>",
  version:'F-"1"', stamp:"2027-01-01 08:00"};
// An old server can return annual data for a range request, with no trunks list.
const annual = {year:"2027", nodes:[
  {...record(9,"B","2026-10-30 12:00"),model:"外场"},...data.nodes,record(10,"C","2027-02-13 09:00")
]};
const legacy = normalizeCalendar(annual,range,"");
assert.deepEqual(legacy.trunks.map(t=>t.code),["B","A","C"]);
assert.equal(legacy.trunks[0].name,"外场");
assert.deepEqual(legacy.nodes,data.nodes);
assert.deepEqual(legacy.methods,[]);
assert.deepEqual(legacy.feature_plans,[]);
assert.equal(legacy.previous,"2026-10-30");
assert.equal(legacy.next,"2027-02-13");
assert.equal(timeline(legacy,3,range,today,e).match(/data-node=/g).length,4);
assert.deepEqual(normalizeCalendar(annual,range,"B").nodes.map(n=>n.id),[3]);
assert.deepEqual(normalizeCalendar({nodes:[],trunks:null},range).trunks,[]);
assert.deepEqual(normalizeCalendar(data,range).trunks,data.trunks);
const featureView = normalizeCalendar({nodes:[],feature_plans:[feature]},range);
assert.deepEqual(featureView.trunks,[{code:"A",name:"A"}]);
assert.match(timeline(withFeaturePlans(featureView),-2,range,today,e),/data-node="-2"/);
assert.throws(()=>normalizeCalendar({},range),/排期数据不完整/);
assert.throws(()=>normalizeCalendar({nodes:[{}]},range),/分支或转测日期/);
const paired = withFeaturePlans({...data, feature_plans:[feature, {...feature,route:4,target:4,stamp:"2027-01-02 09:00"}]});
assert.equal(paired.trunks.length,data.trunks.length+1);
assert.equal(paired.nodes.length,data.nodes.length+2);
const mixed = layout(paired,range,1630);
assert.equal(timeline(paired,3,range,today,e,1630,true).match(/data-lane=/g).length,2);
const f = mixed.events.find(row=>row.n.id===-2);
assert.equal(f.x,mixed.parents.get(2).x);
assert.notEqual(f.lane.y,mixed.events.find(row=>row.n.id===2).lane.y);
assert.equal(f.lane,mixed.events.find(row=>row.n.id===-4).lane);
const featureOnly = withFeaturePlans({...data,nodes:[],feature_plans:[feature]});
const featureHtml = timeline(featureOnly,-2,range,today,e);
assert.match(featureHtml,/data-node="-2" aria-pressed="true"/);
assert.match(featureHtml,/特性 · &lt;feature>/);
assert.match(featureHtml,/关联 A \/ V2/);
assert.match(featureHtml,/class="rl-outcomes"/);
assert.doesNotMatch(featureHtml,/data-node="2"|<feature>|undefined|NaN/);

// B is the source even when the delivery belongs to A. Same-day and earlier
// feature transfers must also leave from the B node, never from the date axis.
const fromB = {...feature,origin:3,origin_trunk:"B",origin_version:"V3",origin_stamp:data.nodes[2].stamp};
for (const stamp of ["2026-12-26 09:00","2027-01-01 08:00","2027-01-04 09:00"]) {
  const branchData = withFeaturePlans({...data,feature_plans:[{...fromB,stamp},
    {...fromB,route:7,target:4,stamp:"2027-01-06 09:00"}]});
  const fork = layout(branchData,range,1300);
  const parent = fork.events.find(row=>row.n.id===3);
  assert.equal(fork.lanes.get(-5).y,parent.lane.y+fork.pitch);
  const rendered = timeline(branchData,3,range,today,e,1300);
  assert.ok(rendered.includes('<path d="M'+parent.x+' '+parent.lane.y+' C'));
  assert.match(rendered,/来自 B · V3/);
  assert.match(rendered,/拉出自 B \/ V3 · 关联 A \/ V2/);
  assert.equal(rendered.match(/class="rl-track"/g).length,2);
  assert.equal(rendered.match(/class="rl-branch"/g).length,3);
  assert.doesNotMatch(rendered,/undefined|NaN/);
}
const clipped = withFeaturePlans(normalizeCalendar({...data,nodes:[],feature_plans:[fromB]},range,"B"));
const outside = timeline(clipped,-2,range,today,e);
assert.match(outside,/stroke-dasharray/);
assert.match(outside,/来自 B · V3/);
assert.doesNotMatch(outside,/data-node="3"|undefined|NaN/);

// Three real forks, only one transfer date. Multiple destinations share a line.
const origin = {...record(11,"B","2026-12-20 09:00"),branches:4};
const trunkNodes = [origin, record(12,"B","2027-01-04 09:00"),record(13,"A","2027-01-04 09:00")];
const fork = {feature:21,code:"B-F01",branch:"fix/alert",name:"<去重>",origin:11,forked_at:"2026-12-22 08:00"};
const delivered = {...fork,route:31,target:12,trunk:"B",main_version:"V12",merged:"2027-01-03 10:00"};
const forks = [delivered, {...fork,route:32,target:13,trunk:"A",main_version:"V13",target_stamp:"2027-01-04 09:00",plan:"2027-01-02 10:00"},
  {...delivered,feature:22,route:33,code:"B-F04"}, {...fork,feature:23,code:"B-F05",forked_at:null}];
const network = {nodes:trunkNodes,trunks:data.trunks,forks,feature_plans:[
  {...delivered,origin_trunk:"B",origin_version:"V11",stamp:"2026-12-28 10:00",version:"F1"}
]};
const connected = withFeaturePlans(normalizeCalendar(network,range,""));
const diagram = timeline(connected,11,range,today,e,1200);
assert.equal(diagram.match(/class="rl-fork-node"/g).length,3);
assert.equal(diagram.match(/class="rl-target"/g).length,3);
assert.match(diagram,/拉出 3 个特性/);
assert.match(diagram,/合入目标<span>合入日期/);
assert.equal(diagram.match(/<button class="rl-branch"/g).length,3);
assert.match(diagram,/B-F01 · 来自 B · V11/);
assert.match(diagram,/已合入 01\/03/);
assert.match(diagram,/计划合入 01\/02/);
assert.match(diagram,/拉出 12\/22/);
assert.match(diagram,/class="rl-today-guide"/);
assert.doesNotMatch(diagram,/\d{2}:\d{2}/);
assert.doesNotMatch(html,/\d{2}:\d{2}/);
assert.equal(diagram.match(/data-fork="/g).length,3);
assert.equal(diagram.match(/data-return="/g).length,3);
assert.equal(diagram.match(/data-return="\d+" data-owner="21"/g).length,2);
assert.match(diagram,/data-return="32"[^>]*>\s*<path [^>]+stroke-dasharray/);
assert.match(diagram,/B V11 的 3 个特性分支/);
assert.match(diagram,/未设目标/);
assert.doesNotMatch(diagram,/<去重>|undefined|NaN/);
const routes = layout(connected,range,1200);
const crowded = layout(withFeaturePlans({...network, forks: Array.from({length:8},(_,i)=>({...delivered,route:31+i})).concat(forks[2])}),range,1200);
assert.ok(crowded.lanes.get(-21).rowHeight >= 8*26);
assert.ok(crowded.lanes.get(-22).y-crowded.lanes.get(-21).y >= crowded.lanes.get(-21).rowHeight/2 + crowded.pitch/2);
const branchRows = [-21,-22,-23].map(id=>routes.lanes.get(id).y);
assert.equal(new Set(branchRows).size,3);
assert.ok(branchRows.every(y=>y>routes.lanes.get("B").y));
assert.deepEqual(routes.lanes.get(-21).targets.map(t=>t.y),[routes.lanes.get("B").y,routes.lanes.get("A").y]);
assert.equal(routes.lanes.get(-23).targets.length,0);
const filteredGraph = timeline(withFeaturePlans(normalizeCalendar(network,range,"B")),11,range,today,e);
assert.match(filteredGraph,/data-jump="13"/);
assert.doesNotMatch(filteredGraph,/data-node="13"|NaN|undefined/);
const receiving = normalizeCalendar({...network,feature_plans:[{
  ...forks[1],origin_trunk:"B",origin_version:"V11",stamp:"2026-12-28 10:00",version:"F1"
}]},range,"A");
const receivingHtml = timeline(withFeaturePlans(receiving),13,range,today,e);
assert.match(receivingHtml,/data-return="32"/);
assert.doesNotMatch(receivingHtml,/data-fork=|data-node="11"|NaN|undefined/);

const trunks = ["行业版","主线","轻量版"].map(code=>({code,name:code}));
const nodes = trunks.flatMap(({code},i)=>Array.from({length:22},(_,j)=>
  record(i*22+j,code,shiftDay(today,3*j-30)+" 09:00")));
const dense = layout({trunks,nodes},range,760);
assert.equal(dense.main.code,"主线");
assert.equal(dense.lanes.get("主线").y,dense.top+dense.pitch);
assert.ok(dense.width>760);
for (const [i,entry] of dense.events.entries()) {
  assert.equal(entry.x,dense.days[Math.floor(i/3)].x);
  if (i>=3) assert.ok(entry.x-dense.events[i-3].x>=140);
}
const one = timeline({trunks,nodes:nodes.slice(0,1)},0,range,"2028-01-01",e,760);
assert.doesNotMatch(one,/rl-now|rl-curve-|NaN|undefined/);
assert.equal(one.match(/class="rl-track"/g).length,1);
assert.match(one,/class="rl-date-axis"/);
assert.match(one,/data-node="0" aria-pressed="true"/);
const gap = timeline({nodes:[],previous:"2026-11-19",next:"2027-02-12"},null,range,today,e);
assert.match(gap,/data-locate="2026-11-19"/);
assert.match(gap,/data-locate="2027-02-12"/);
assert.doesNotMatch(gap,/data-node=/);

// The synthetic click following a pan must not open a new version draft.
const handlers = {}, moves = [], adds = [];
const view = {
  clientWidth:800,scrollWidth:800,scrollLeft:0,dataset:{days:84},
  addEventListener(key, fn) { handlers[key]=fn; }, hasAttribute:()=>false, setPointerCapture() {},
  classList:{add() {},remove() {}},
};
const lane = {dataset:{lane:"C"},getBoundingClientRect:()=>({left:160}),
  parentElement:{dataset:{from:"2026-12-15",bounds:"200,300"},getBoundingClientRect:()=>({left:0})}};
const pointer = {isPrimary:true,button:0,pointerId:1,clientX:250,clientY:90,
  detail:1,target:{closest:()=>lane},preventDefault(){},stopPropagation(){}};
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
const unbind = bindTimeline(view, delta=>moves.push(delta),()=>{},(...args)=>adds.push(args));
handlers.pointerdown(pointer);
handlers.pointermove({...pointer,buttons:1,clientX:200});
handlers.pointerup(pointer);
handlers.click(pointer);
assert.equal(moves.length,1);
assert.deepEqual(adds,[]);
handlers.pointerdown(pointer);
handlers.pointerup(pointer);
handlers.click(pointer);
assert.deepEqual(adds,[["C","2026-12-16"]]);
unbind();
delete globalThis.ResizeObserver;
console.log("PASS horizontal release graph: dates, branches, same-day alignment, dense plans, escaping and gaps");
