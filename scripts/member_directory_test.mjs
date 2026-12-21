import assert from "node:assert/strict";
import { filterMembers } from "../static/member-directory.js";

const members = Object.freeze([
  { id: 3, name: "王敏", account: "WangM", title: "交付经理", tags: ["排期"], skills: ["SQL", "质量评审"] },
  { id: 1, name: "陈宁", account: "ChenN", title: "研发", responsibilities: "编译器", expertise: "Rust", skills: ["SQL"] },
  { id: 2, name: "王宁", tags: null, skills: null },
]);
const ids = query => filterMembers(members, query).map(member => member.id);
assert.equal(filterMembers(members, "  "), members);
assert.deepEqual(ids("王"), [3, 2]);
assert.deepEqual(ids("WANGm"), [3]);
assert.deepEqual(ids("  排期   sql  交付 "), [3]);
assert.deepEqual(ids("编译  rust"), [1]);
assert.deepEqual(ids("陈 排期"), []);
assert.deepEqual(ids("[.*]"), []);
assert.deepEqual(ids(""), [3, 1, 2]);
console.log("PASS member search, incomplete profiles and original roster order");
