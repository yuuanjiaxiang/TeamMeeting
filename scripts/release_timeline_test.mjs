import assert from "node:assert/strict";
import { layout, normalizeCalendar, period, shiftDay, timeline, withFeaturePlans } from "../static/release-timeline.js";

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
assert.equal(html.match(/stroke="url\(#rl-curve-/g).length,2);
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
const p = id => graph.events.find(entry=>entry.n.id===id);
assert.ok(p(1).x < p(2).x && p(2).x < p(4).x);
assert.equal(p(2).x,p(3).x);
assert.equal(p(2).x,graph.dayX(today));
assert.ok(p(2).lane.y < graph.mid && p(3).lane.y > graph.mid);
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
const f = mixed.events.find(row=>row.n.id===-2);
assert.equal(f.x,p(2).x);
assert.notEqual(f.lane.y,mixed.events.find(row=>row.n.id===2).lane.y);
assert.equal(f.lane,mixed.events.find(row=>row.n.id===-4).lane);
const featureOnly = withFeaturePlans({...data,nodes:[],feature_plans:[feature]});
const featureHtml = timeline(featureOnly,-2,range,today,e);
assert.match(featureHtml,/data-node="-2" aria-pressed="true"/);
assert.match(featureHtml,/特性 · &lt;feature>/);
assert.match(featureHtml,/关联 A \/ V2/);
assert.doesNotMatch(featureHtml,/data-node="2"|<feature>|undefined|NaN/);

const trunks = ["行业版","主线","轻量版"].map(code=>({code,name:code}));
const nodes = trunks.flatMap(({code},i)=>Array.from({length:22},(_,j)=>
  record(i*22+j,code,shiftDay(today,3*j-30)+" 09:00")));
const dense = layout({trunks,nodes},range,760);
assert.equal(dense.main.code,"主线");
assert.equal(dense.lanes.get("主线").y,dense.mid);
assert.ok(dense.width>760);
for (const [i,entry] of dense.events.entries()) {
  assert.equal(entry.x,dense.days[Math.floor(i/3)].x);
  if (i>=3) assert.ok(entry.x-dense.events[i-3].x>=140);
}
const one = timeline({trunks,nodes:nodes.slice(0,1)},0,range,"2028-01-01",e,760);
assert.doesNotMatch(one,/rl-now|rl-curve-|NaN|undefined/);
assert.match(one,/data-node="0" aria-pressed="true"/);
const gap = timeline({nodes:[],previous:"2026-11-19",next:"2027-02-12"},null,range,today,e);
assert.match(gap,/data-locate="2026-11-19"/);
assert.match(gap,/data-locate="2027-02-12"/);
assert.doesNotMatch(gap,/data-node=/);
console.log("PASS horizontal release graph: dates, branches, same-day alignment, dense plans, escaping and gaps");
