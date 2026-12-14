import assert from "node:assert/strict";
import { createCpdBoard, reportHtml } from "../static/cpd-board.js";

const escape = value => String(value).replaceAll("<", "&lt;");
const data = {
  org: 1, team: "RS", totals: { runs: 3, failed: 1, done: 1, waiting: 1 },
  teams: [{ name: "<bad>", runs: 3 }], issue_count: 1, sources: [],
  stages: [{ name: "部署", key: "deploy", fail_pct: 50, samples: 2, avg_ms: 1000, ms: 2000 }],
  signals: [{ title: "部署", evidence: "失败 1 次", advice: "核对目标环境" }],
  issues: [{ team: "RS", source: "<script>", profile: 1, run: "abc", stage: "deploy", status: "failed", age: 90 }],
};
const html = reportHtml(data, escape);
for (const phrase of ["33.3%", "50%", "核对目标环境", "1.5 分钟", "&lt;script>", "&lt;bad>"]) {
  assert.ok(html.includes(phrase), phrase);
}
assert.doesNotMatch(html, /<bad>|<script>/);
assert.match(reportHtml({ ...data, totals: {} }, escape), /暂无运行/);
const elements = {};
globalThis.document = { getElementById(id) {
  return elements[id] ??= { addEventListener(name, callback) { this[name] = callback; },
    replaceChildren() { this.innerHTML = ""; } };
} };
globalThis.location = { origin: "https://test.invalid" };
let user = "one", admin = false;
const pending = [];
const board = createCpdBoard({ api: url => new Promise(resolve => pending.push({resolve, url})),
  escapeHtml: escape, periodQuery: () => "from=2026-01-01", active: () => true, isAdminView: () => admin,
  context: () => user });
const old = board.load();
elements.cpdScope.value = "tree";
const fresh = elements.cpdScope.change();
assert.match(pending[1].url, /scope=tree/);
pending[1].resolve(data);
await fresh;
pending[0].resolve({ ...data, team: "old" });
await old;
assert.match(elements.cpdStamp.textContent, /^RS/);
assert.doesNotMatch(elements.cpdReport.innerHTML, /管理上报源/);
user = "two";
admin = true;
const next = board.load();
assert.match(pending[2].url, /scope=unit/);
pending[2].resolve(data);
await next;
assert.match(elements.cpdReport.innerHTML, /管理上报源/);
board.reset();
assert.equal(elements.cpdReport.innerHTML, "");
console.log("CPD UI: ratios, escaping, empty result, race, permissions and reset OK");
