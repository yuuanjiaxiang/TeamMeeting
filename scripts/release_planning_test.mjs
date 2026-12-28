import assert from "node:assert/strict";
import { datePayload, mergeForm, forkForm, importPanel, nodeForm, presetForm, presetRows } from "../static/release-planning.js";

const escape = text => String(text).replaceAll("<","&lt;").replaceAll('"',"&quot;");
const blank = presetForm(escape,"");
assert.equal(blank.match(/data-level=/g).length,1);
assert.match(blank,/data-add-feature/);
assert.match(blank,/data-add-main/);
assert.doesNotMatch(blank,/undefined|null|readonly/);
const picker = presetForm(escape,"B",null,[],{trunks:[{code:"B",name:"<标准系列>"}],day:"2027-01-04"});
assert.match(picker,/data-plan-trunk/);
assert.match(picker,/value="B" selected>&lt;标准系列> · B/);
assert.match(picker,/data-day="2027-01-04"/);
assert.match(picker,/选择版本号/);

const main = {trunk:"B",version:"V11",test_plan:"2027-01-04 15:30"};
const source = {...main,id:1,code:"N11"};
const draft = {...main,id:2,version:"<xx1>",code:"<xx1>"};
const catalog = [source,draft,{...source,id:3,trunk:"A"}];
const correction = nodeForm(escape,draft);
assert.match(correction,/value="&lt;xx1>"/);
assert.match(correction,/name="test_plan"\s+value="2027-01-04"/);
assert.doesNotMatch(correction,/undefined|null|readonly/);
const featureEdit = forkForm(escape,null,catalog,false,
  {feature:{id:8,origin:3,name:"<fix>",branch:"fix/log",subsystem:"日志"}},"origin");
assert.match(featureEdit,/option value="3" selected>A/);
assert.match(featureEdit,/&lt;fix>/);
assert.doesNotMatch(featureEdit,/undefined|null|<fix>/);
const fork = forkForm(escape,source,catalog,false);
assert.match(fork,/name="origin" required>\s*<option value="1">B · V11/);
assert.match(fork,/预计合入分支<select name="trunk" data-destination/);
assert.match(fork,/name="target"[\s\S]+value="3" data-trunk-code="A" hidden disabled>\s*V11/);
assert.doesNotMatch(fork,/data-convert|readonly|<xx1>/);
const convert = forkForm(escape,draft,catalog,true);
assert.match(convert,/data-convert="2"/);
assert.match(convert,/value="2027-01-04" data-original="2027-01-04 15:30" readonly/);
assert.doesNotMatch(convert,/option value="2"|<xx1>/);
const feature = {code:'F"1',revision:"<x>",feature_test_plan:"2026-12-30 18:30"};
const edit = presetForm(escape,"B",main,[feature]);
assert.equal(edit.match(/readonly/g).length,2);
assert.match(edit,/value="2026-12-30"/);
assert.match(edit,/value="2027-01-04"/);
const merge=mergeForm(escape,{...main,route:3,plan:"2027-01-04 15:30",main_version:"V11"},[],[],true);
assert.match(merge,/type="date" name="plan"\s+value="2027-01-04"/);
assert.doesNotMatch(blank+picker+edit+fork+convert+merge+correction,/datetime-local|value="[^"]*\d\d:\d\d/);
assert.equal(datePayload({value:"2027-01-04",dataset:{original:main.test_plan}}),main.test_plan);
assert.equal(datePayload({value:"2027-01-05",dataset:{original:main.test_plan}}),"2027-01-05");
assert.equal(datePayload({value:"",dataset:{original:main.test_plan}}),"");
assert.match(edit,/&lt;x>/);
assert.doesNotMatch(edit,/<x>|data-code="F"1|data-remove|data-add-main/);

const row = (level,version,time,code) => ({
  dataset:{level}, querySelector:selector=>selector==="[data-version]"
    ? {value:version,dataset:{code}} : {value:time.slice(0,10),dataset:{original:time}}
});
const form = {querySelectorAll:()=>[
  row("main","V11",main.test_plan,"B"),
  row("feature","D01",feature.feature_test_plan,"F01"),
  row("feature"," feature/sync ","2027-01-02"),
  row("main","V12","2027-01-08")
]};
assert.deepEqual(presetRows(form,"B"),[
  {feature:false, version:"B / V11", time:main.test_plan},
  {feature:true, version:"F01 / D01", time:feature.feature_test_plan},
  {feature:true, version:"feature/sync", time:"2027-01-02"},
  {feature:false, version:"B / V12", time:"2027-01-08"}
]);
assert.equal(presetRows(form,"").at(-1).version,"V12");
assert.match(importPanel("tickets"),/data-kind="tickets"/);
assert.match(importPanel("plan"),/增加缩进/);
console.log("PASS release planning: branches, independent times, escaping and separate templates");
