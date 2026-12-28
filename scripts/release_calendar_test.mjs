import assert from "node:assert/strict";
import { calendarDays, dayDialog, yearView } from "../static/release-calendar.js";
import { presetForm } from "../static/release-planning.js";
import { planSource, trunkButton, trunkSettings } from "../static/release-trunks.js";

const escape = text => String(text).replaceAll("<","&lt;").replaceAll('"',"&quot;");
const leap = "2028-02-29";
const mark = {id:5, day:leap, time:"", label:"特性数据结束", version:"<v>", note:"<script>foo"};
const data = {
  year:"2028",
  nodes:[
    {id:1, trunk:"A", version:"T1", test_plan:"2027-12-31 10:00", tested:"2028-01-02 08:00"},
    {id:2, trunk:"B", version:"T2", test_plan:leap+" 10:00", tested:leap+" 11:00"},
    {id:3, trunk:"B", version:"T3", test_plan:"2028-12-29 10:00", tested:"2028-12-31 08:00"}
  ],
  feature_plans:[{route:4, stamp:leap+" 12:00", version:"<f>", branch:"test", trunk:"B", main_version:"T2"}],
  milestones:[mark, {...mark,id:6,day:"2028-03-01",label:'<a "b">'}, {...mark,id:7,day:"2028-03-02",label:"二次转测"}]
};
data.days = calendarDays(data);
assert.equal(data.days.size,6);
assert.equal(data.days.get("2028-01-02")[0].target, "2027-12-31");
assert.deepEqual(data.days.get(leap).map(item=>item.time),["","11:00","12:00"]);
assert.equal(data.days.get(leap)[1].detail,undefined);
assert.equal(data.days.get("2028-12-29")[0].label,"主干预计转测");
assert.equal(data.days.get("2028-12-31")[0].label,"主干实际转测");

const html = yearView(2028,data.days,leap,escape,true);
assert.equal(html.match(/<table /g).length,12);
assert.equal(html.match(/data-cal-day=/g).length,366);
assert.match(html,/aria-current="date" class="rl-cal-day transfer multiple"/);
assert.match(html,/转测 5 天/);
assert.match(html,/rl-cal-day stage/);
assert.doesNotMatch(html,/<a "b">|<v>|<f>|undefined|null/);
const common = yearView(2027,new Map(),leap,escape,false);
assert.equal(common.match(/data-cal-day=/g).length,365);
assert.doesNotMatch(common,/2027-02-29|aria-current|添加标记/);
assert.match(common,/2027-12-31/);
const readOnly = dayDialog(leap,data,{},escape).content;
assert.match(readOnly,/data-jump="-4"/);
assert.match(readOnly,/data-jump="2"/);
assert.match(readOnly,/&lt;script>/);
assert.doesNotMatch(readOnly,/data-(calendar-preset|edit-mark|delete-mark)|<form|<script>|<v>|<f>/);
const rights = {create:true,preset:true,remove:true,edit:true};
const editable = dayDialog(leap,data,rights,escape).content;
assert.equal(editable.match(/data-edit-mark=/g).length,1);
assert.equal(editable.match(/data-delete-mark=/g).length,1);
assert.match(editable,/data-calendar-preset="2028-02-29"/);
assert.match(editable,/data-label="特性数据结束"/);
assert.doesNotMatch(editable,/<a "b">/);
const form = dayDialog(leap,data,rights,escape,mark).content;
assert.match(form,/data-id="5"/);
assert.match(form,/value="&lt;v>"/);
assert.match(presetForm(escape,"",null,[],{trunks:[],day:leap}),/value="2028-02-29"/);
assert.doesNotMatch(html+readOnly+editable,/\d\d:\d\d|type="time"/);
assert.match(dayDialog(leap,data,rights,escape,{...mark,time:"15:32"}).content,/name="time" type="hidden" value="15:32"/);
const trunks = [{code:"A",name:"<A>",inherit_from:1},{code:"B",name:"local"}];
const settings = trunkSettings({parent:{id:1,name:"<上级>"},available:trunks,trunks},escape);
assert.match(settings,/value="A" checked/);
assert.doesNotMatch(settings,/value="B" checked|<上级>|<A>/);
assert.doesNotMatch(trunkSettings({parent:null,available:[],trunks},escape),/data-op="inherit"/);
assert.doesNotMatch(trunkButton("MO",false,escape),/data-trunks/);
assert.equal(planSource(trunks,{...data.nodes[0],follow_test_plan:1}),"跟随上级");
assert.equal(planSource(trunks,{...data.nodes[0],follow_test_plan:0}),"本地排期");
assert.equal(planSource(trunks,data.nodes[1]),"");
console.log("PASS release calendar: year boundaries, transfer days, custom labels, permissions and escaping");
