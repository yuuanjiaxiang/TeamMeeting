import assert from "node:assert/strict";
import { period, shiftDay, timeline } from "../static/release-timeline.js";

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
assert.equal(html.match(/<path /g).length,2);
assert.equal(html.match(/data-node=/g).length,4);
assert.equal(html.match(/<time /g).length,2);
assert.match(html,/data-node="3" aria-pressed="true"/);
assert.match(html,/data-branches="1"/);
assert.match(html,/&lt;主线/);
assert.doesNotMatch(html,/<tag>|无排期|<table|月份|undefined|NaN/);
assert.ok(html.indexOf("2026-12-29")<html.indexOf("2027-01-01"));
assert.ok(html.indexOf('data-node="2"')<html.indexOf('data-node="4"'));
const gap = timeline({nodes:[],previous:"2026-11-19",next:"2027-02-12"},null,range,today,e);
assert.match(gap,/data-locate="2026-11-19"/);
assert.match(gap,/data-locate="2027-02-12"/);
assert.doesNotMatch(gap,/data-node=/);
console.log("PASS release timeline: date windows, ordering, branches, same-day plans, escaping and empty periods");
