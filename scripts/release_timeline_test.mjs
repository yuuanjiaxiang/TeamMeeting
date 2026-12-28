import assert from "node:assert/strict";
import { bindTimeline, dayBoundaries, layout, normalizeCalendar, period, shiftDay, timeline, withFeaturePlans } from "../static/release-timeline.js";

const today = "2027-01-01";
const range = period(today, 84);
assert.deepEqual(range, {from:"2026-11-20", to:"2027-02-11"});
for (const days of [15,30,45,60,90,120]) {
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
assert.match(html,/class="rl-ruler"/);
assert.doesNotMatch(html,/rl-curve-|class="rl-lines"[^>]*>\s*<svg/);
assert.equal(html.match(/data-node=/g).length,4);
assert.ok(html.match(/class="rl-day"/g).length>=5);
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
assert.equal(four.rows.length,4);
assert.equal(new Set(four.events.map(item=>item.x)).size,1);
assert.equal(new Set(four.events.map(item=>item.lane.y)).size,4);
const parallelHtml = timeline(parallel,1,range,today,e);
const trackPositions = [...parallelHtml.matchAll(/class="rl-rail-bg" style="top:(\d+)px/g)].map(m=>Number(m[1]));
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
assert.ok(p(2).lane.y < p(3).lane.y);
assert.ok(graph.dayX("2026-12-31") > p(1).x && graph.dayX("2026-12-31") < p(2).x);
assert.ok(graph.dayX("2027-01-02") > p(4).x);
assert.ok(graph.width>1630);
assert.ok(layout(data,period(today,120),1920).width>1920);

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
assert.equal(paired.trunks.length,data.trunks.length);
assert.equal(paired.nodes.length,data.nodes.length+2);
const mixed = layout(paired,range,1630);
assert.equal(timeline(paired,3,range,today,e,1630,true).match(/data-lane=/g).length,2);
const f = mixed.events.find(row=>row.n.id===-2);
assert.equal(f.x,p(2).x);
assert.notEqual(f.lane.y,mixed.events.find(row=>row.n.id===2).lane.y);
assert.notEqual(f.lane,mixed.events.find(row=>row.n.id===-4).lane);
const featureOnly = withFeaturePlans({...data,nodes:[],feature_plans:[feature]});
const featureHtml = timeline(featureOnly,-2,range,today,e);
assert.match(featureHtml,/data-node="-2" aria-pressed="true"/);
assert.match(featureHtml,/&lt;feature>/);
assert.match(featureHtml,/预计合入 A · V2/);
assert.match(featureHtml,/→ A · V2<\/small>/);
assert.doesNotMatch(featureHtml,/data-node="2"|<feature>|undefined|NaN/);

// Source B stays in the caption. With only a test date, no fork or return may be inferred.
const fromB = {...feature,origin:3,origin_trunk:"B",origin_version:"V3",origin_stamp:data.nodes[2].stamp};
for (const stamp of ["2026-12-26 09:00","2027-01-01 08:00","2027-01-04 09:00"]) {
  const branchData = withFeaturePlans({...data,feature_plans:[{...fromB,stamp},
    {...fromB,route:7,target:4,stamp:"2027-01-06 09:00"}]});
  const fork = layout(branchData,range,1300);
  const parent = fork.events.find(row=>row.n.id===3);
  assert.equal(fork.lanes.get("f-2").y,parent.lane.y+60);
  const rendered = timeline(branchData,3,range,today,e,1300);
  assert.doesNotMatch(rendered,/rl-entry-path|rl-return|rl-span|rl-fork-mark|rl-merge-mark/);
  assert.ok(rendered.includes('class="rl-test-mark" d="M'+fork.dayX(stamp.slice(0,10))+' '));
  assert.match(rendered,/拉出自 B · V3/);
  assert.match(rendered,/B · V3 → A · V2/);
  assert.equal(rendered.match(/class="rl-track"/g).length,2);
  assert.equal(rendered.match(/class="rl-branch"/g).length,2);
  assert.doesNotMatch(rendered,/undefined|NaN/);
}
const clipped = withFeaturePlans(normalizeCalendar({...data,nodes:[],feature_plans:[fromB]},range,"B"));
const outside = timeline(clipped,-2,range,today,e);
assert.match(outside,/转测 01\/01/);
assert.match(outside,/拉出自 B · V3/);
assert.doesNotMatch(outside,/data-node="3"|undefined|NaN/);

const intent = {...fromB,route:null,intent:8,main_version:null,target:null,plan:"2027-01-12 12:00",forked_at:"2026-12-28 12:00"};
const show = n=>timeline(withFeaturePlans({...data,flows:[n]}),"i8",range,today,e);
assert.match(show(intent),/rl-flow planned active/);
assert.match(show(intent),/stroke-dasharray="6 5"/);
assert.match(show(intent),/预计合入 01\/12/);
assert.match(show(intent),/A · 版本待定/);
assert.match(show({...intent,merged:"2027-01-10"}),/已合入 01\/10/);
assert.doesNotMatch(show({...intent,merged:"2027-01-10"}),/stroke-dasharray/);
assert.match(show({...intent,trunk:null,plan:null,intent:null,rev_id:9}),/data-node="u9"/);

const dated = {...intent,feature_test_plan:"2027-01-05 11:00",target:2,target_stamp:data.nodes[1].stamp};
const fig = show(dated);
assert.match(fig,/拉出 12\/28/);
assert.match(fig,/转测 01\/05/);
assert.doesNotMatch(fig,/\d\d:\d\d/);
const forkGraph=layout(withFeaturePlans({...data,flows:[dated]}),range,1200);
const forkX=forkGraph.dayX("2026-12-28");
const branchB=forkGraph.lanes.get("B");
const sourceNode=forkGraph.events.find(t=>t.n.id===dated.origin);
assert.match(fig,/class="rl-leaf source"[^>]*>\s*<button class="rl-node" data-node="3"/);
assert.match(fig,/class="rl-caption planned active"/);
assert.match(fig,/class="rl-row-bg active"/);
assert.match(fig,/class="rl-origin active" data-link-flow="i8" data-source="3"/);
assert.ok(fig.includes(`class="rl-entry-path" d="M${sourceNode.x} ${branchB.y} `));
assert.ok(fig.includes(` H${forkX}"/`));
assert.doesNotMatch(show({...dated,origin_trunk:null}),/rl-entry-path|undefined/);
assert.doesNotMatch(show({...dated,forked_at:null}),/rl-entry-path|rl-fork-mark/);
assert.doesNotMatch(show({...dated,forked_at:"2026-11-17"}),/rl-entry-path|rl-fork-mark/);
const noPackage=timeline(withFeaturePlans({...data,nodes:[],flows:[dated]}),"i8",range,today,e);
assert.match(noPackage,/rl-entry-path/);
assert.match(noPackage,/data-source=""/);
assert.doesNotMatch(noPackage,/data-node="3"|undefined|NaN/);
// Multiple targets and same-day builds must keep the exact parent ID, even when the dates coincide.
const twoTargets=[{...dated,origin:4,origin_trunk:"A",origin_version:"V4",forked_at:today,trunk:"B",target:3},
  {...dated,origin:4,origin_trunk:"A",origin_version:"V4",forked_at:today,intent:9}];
const shared=timeline(withFeaturePlans({...data,flows:twoTargets}),4,range,today,e,1630);
assert.equal(shared.match(/rl-origin active/g).length,2);
assert.equal(shared.match(/data-source="4"/g).length,2);
assert.equal(shared.split(`class="rl-entry-path" d="M${p(4).x} ${p(4).lane.y} `).length,3);
assert.equal(shared.split(`class="rl-fork-mark" cx="${graph.dayX(today)}"`).length,3);
assert.doesNotMatch(shared,/NaN|undefined/);
assert.equal(shared.match(/class="rl-return-path"/g).length,2);
assert.match(fig,/class="rl-return planned active"[^>]*stroke="#bf650b"[^>]*>\s*<path class="rl-return-path"[^>]*stroke-dasharray="6 5"/);
const mergeX=forkGraph.dayX("2027-01-12");
assert.ok(fig.includes(`class="rl-return-path" d="M${mergeX} ${forkGraph.lanes.get("A").y+3} `));
assert.ok(fig.includes(` H${mergeX}" stroke-dasharray="6 5"`));
const done=show({...dated,merged:"2027-01-10"});
assert.match(done,/class="rl-return merged active"[^>]*stroke="#008466"/);
assert.doesNotMatch(done,/stroke-dasharray/);
assert.ok(done.includes(`class="rl-return-head" d="M${forkGraph.dayX("2027-01-10")} ${forkGraph.lanes.get("A").y+3} l-5 8`));
// A destination without a version still has a rail. The arrow must point down to it.
const pending={...dated,trunk:"C",target:null,main_version:null};
const toC=show(pending);
const emptyRail=layout(withFeaturePlans({...data,flows:[pending]}),range,1200).lanes.get("C");
assert.ok(toC.includes(`class="rl-return-head" d="M${mergeX} ${emptyRail.y-3} l-5 -8`));
assert.doesNotMatch(show({...dated,trunk:null}),/rl-return/);
assert.doesNotMatch(show({...dated,plan:null}),/rl-return/);
assert.doesNotMatch(show({...dated,plan:"2027-03-01"}),/rl-return/);
const sameDay=show({...dated,plan:today});
assert.ok(sameDay.includes(`class="rl-merge-mark" cx="${forkGraph.dayX(today)}"`));
assert.ok(sameDay.includes(`class="rl-return-head" d="M${forkGraph.dayX(today)+54} ${forkGraph.lanes.get("A").y+3} `));
const sameTrunk=show({...dated,trunk:"B",target:3,plan:today});
assert.ok(sameTrunk.includes(`class="rl-return-head" d="M${forkGraph.dayX(today)+54} ${branchB.y+3} `));
for (const [kind,day] of [["fork","2026-12-28"],["merge","2027-01-12"]]) {
  assert.ok(fig.includes(`class="rl-${kind}-mark" cx="${graph.dayX(day)}"`));
}
assert.ok(fig.includes(`class="rl-test-mark" d="M${graph.dayX("2027-01-05")} `));
assert.match(show({...dated,plan:"2026-12-28",feature_test_plan:"2026-12-28"}),/拉出 12\/28 · 预计合入 12\/28/);
assert.doesNotMatch(show({...dated,plan:null}),/rl-merge-mark/);
const lateTransfer=show({...dated,feature_test_plan:"2027-01-20"});
assert.ok(lateTransfer.includes(` H${graph.dayX("2027-01-12")}" stroke=`));
assert.match(lateTransfer,/转测 01\/20/);
const unknown=show({...dated,plan:null,feature_test_plan:null,forked_at:null});
assert.doesNotMatch(unknown,/rl-span|rl-fork-mark|rl-test-mark|rl-merge-mark/);
assert.match(unknown,/日期待定/);

const trunks = ["行业版","主线","轻量版"].map(code=>({code,name:code}));
const nodes = trunks.flatMap(({code},i)=>Array.from({length:22},(_,j)=>
  record(i*22+j,code,shiftDay(today,3*j-30)+" 09:00")));
const dense = layout({trunks,nodes},range,760);
assert.equal(dense.rows[1].code,"主线");
assert.equal(dense.lanes.get("主线").y,dense.rows[1].y);
assert.ok(dense.width>760);
for (const [i,entry] of dense.events.entries()) {
  assert.equal(entry.x,dense.days[Math.floor(i/3)].x);
  if (i>=3) assert.ok(entry.x-dense.events[i-3].x>=110);
}
const one = timeline({trunks,nodes:nodes.slice(0,1)},0,range,"2028-01-01",e,760);
assert.doesNotMatch(one,/rl-now|rl-curve-|NaN|undefined/);
assert.equal(one.match(/class="rl-track"/g).length,1);
assert.doesNotMatch(one,/class="rl-date-axis"/);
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
