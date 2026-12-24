import assert from "node:assert/strict";
import { filterSfds, sfdsDetails, sfdsPanel, matchStar } from "../static/release-sfds.js";

const e = value => String(value).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll('"',"&quot;");
const req = (businessNo,children=[]) => ({businessNo,subType:businessNo.slice(0,2),name:"<b>测试</b>",process:"测试",children});
const doc = {
  sfdsNo:"S2026", nameEn:"FeaExample", name:"<img onerror=1>", process:"完成", machineVersion:null, requirementsReady:true,
  requirements:[req("SR1",[req("AR1"), req("AR2")]), req("SR2",[req("AR3")])],
  versions:[{revision:"V.01",route:31,trunk:"B",version:"V10"},{feature:3,revision:'"draft"'}]
};
const markup = sfdsPanel({items:[doc,{...doc,sfdsNo:"S2027",versions:[],requirements:[],requirementsReady:false}],
  sync:{last_success:"2026-12-24T11:10:11",error:"<script>"}},e);
assert.match(markup,/共 2 条特性　已匹配 1　未匹配 1/);
assert.match(markup,/SR 2　AR 3/);
assert.match(markup,/SR1.*AR1.*AR2.*SR2.*AR3/s);
assert.doesNotMatch(markup,/<img|<script>|<b>测试|undefined|null/);
assert.match(markup,/data-trace="31"/);
assert.match(markup,/data-feature-id="3" data-pending="&quot;draft&quot;"/);
assert.match(markup,/等待重试/);
assert.doesNotMatch(markup,/data-from-star/);
assert.match(sfdsPanel({items:[doc]},e,true),/data-from-star="S2026"/);
assert.equal(matchStar([doc],"V1.FeaExample.01","",""),doc);
assert.equal(matchStar([doc],"V1.FeaExample.Build202612241200","",""),null);
assert.equal(matchStar([doc],"FeaExampleExtra","",""),null);
const other = {...doc,sfdsNo:"S2027"};
assert.equal(matchStar([doc,other],"V1.FeaExample.01","",""),null);
assert.equal(matchStar([doc,other],"V1.FeaExample.01","feature/S2027",""),other);
assert.match(sfdsDetails({...doc,requirements:[]},e),/尚未关联需求/);
assert.match(sfdsPanel({items:[],sync:null},e),/等待首次同步/);
const parts = ["S2026 SR1 AR1 AR2 SR2 AR3","S2027"].map(textContent => {
  const details={open:false};
  return {textContent,details,querySelector:()=>details};
});
const empty = {};
const panel = { querySelector:()=>empty, querySelectorAll:()=>parts };
function search(value) {
  filterSfds({value,closest:()=>panel});
  return parts.map(p=>[p.hidden,p.details.open]);
}
assert.deepEqual(search(" ar3 "),[[false,true],[true,false]]);
assert.equal(empty.hidden,true);
assert.deepEqual(search("missing"),[[true,false],[true,false]]);
assert.equal(empty.hidden,false);
assert.deepEqual(search(""),[[false,false],[false,false]]);
console.log("PASS SFDS catalog rendering, nested requirements, escaping, filter and empty states");
