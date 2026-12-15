import assert from "node:assert/strict";
import { growth } from "../static/atlas-charts.js";
import { mapContent } from "../static/atlas-render.js";
import { entryEditor, grantPanel } from "../static/atlas-forms.js";

const axes=["专业深度","问题解决","交付执行","协作影响","规划判断","培养他人"];
const latest={kind:"assessment",day:"2026-12-01",levels:[4,3,5,5,5,4],role_id:20};
const earlier={kind:"assessment",day:"2026-10-01",levels:[4,2,5,5,4,4]};
assert.match(growth([],axes),/尚无/);
assert.doesNotMatch(growth([latest],axes),/NaN|Infinity/);
const chart=growth([latest,earlier],axes);
assert.equal(chart.match(/class="at-track"/g).length,6);
assert.equal(chart.match(/class="at-curve"/g).length,1);
assert.match(chart,/data-sample="0"[^>]+data-date="2026-10-01"/);
assert.match(chart,/data-sample="1"[^>]+data-levels="4,3,5,5,5,4"/);

const escape=s=>String(s).replaceAll("<","&lt;");
const grants=grantPanel({users:[{id:1,active:true,display_name:"测试<人",username:"demo"}],
  grants:[],orgs:[{id:2,path:"ess/mo"}]},escape,2);
assert.match(grants,/role="combobox"/);
assert.match(grants,/测试&lt;人/);
assert.match(grants,/value="2" selected/);
assert.match(grants,/保存四图授权/);
assert.doesNotMatch(grants,/name="map_key"|value="self"/);
const rights={edit:[2],read:[],self:[]};
const d={maps:{business:rights,talent:rights},axes,selected:2,orgs:[{id:2,name:"MO",path:"ess/mo"}],
  member:3,people:[{id:3,name:"周<明",org_id:2}],entries:[latest,earlier],related:[],
  references:[{kind:"role",id:20,title:"交付岗位",team:"ESS"},{kind:"goal",id:21,title:"版本<交付",team:"ESS"}]};
const talent=mapContent("talent",d,{kind:"all"},escape);
assert.match(talent,/role="combobox"/);
assert.match(talent,/周&lt;明/);
assert.match(talent,/关联岗位 · ESS · 交付岗位/);
assert.doesNotMatch(talent,/data-filter="axis"/);

d.entries=[{kind:"goal",org_id:2,id:22,goal_id:21,title:"本层交付",current:1,baseline:0,target:3}];
const business=mapContent("business",d,{},escape);
assert.match(business,/上层目标 · ESS · 版本&lt;交付/);
assert.equal(business.match(/class="at-goal"/g).length,1);
const form={elements:{goal_id:{value:"21"},role_id:{value:"20"},member_id:{value:"3"}}};
const values=entryEditor({d,key:"business",kind:"project",form,e:escape});
assert.match(form.innerHTML,/label="本层".*本层交付/);
assert.match(form.innerHTML,/label="上层".*ESS · 交付岗位/);
assert.deepEqual(values(),{kind:"project",org_id:2,version:0,member_id:3,goal_id:21,role_id:20});
console.log("PASS atlas: employee search, six-series chart and current-team forms with ancestor links");
