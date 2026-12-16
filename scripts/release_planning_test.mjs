import assert from "node:assert/strict";
import { importPanel, presetForm, presetRows } from "../static/release-planning.js";

const escape = text => String(text).replaceAll("<","&lt;").replaceAll('"',"&quot;");
const blank = presetForm(escape,"");
assert.equal(blank.match(/data-level=/g).length,1);
assert.match(blank,/data-add-feature/);
assert.match(blank,/data-add-main/);
assert.doesNotMatch(blank,/undefined|null|readonly/);

const main = {trunk:"B",version:"V11",test_plan:"2027-01-04 15:30"};
const feature = {code:'F"1',revision:"<x>",feature_test_plan:"2026-12-30 18:30"};
const edit = presetForm(escape,"B",main,[feature]);
assert.equal(edit.match(/readonly/g).length,2);
assert.match(edit,/2026-12-30T18:30/);
assert.match(edit,/2027-01-04T15:30/);
assert.match(edit,/&lt;x>/);
assert.doesNotMatch(edit,/<x>|data-code="F"1|data-remove|data-add-main/);

const row = (level,version,time,code) => ({
  dataset:{level}, querySelector:selector=>selector==="[data-version]"
    ? {value:version,dataset:{code}} : {value:time}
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
