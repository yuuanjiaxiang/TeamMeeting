import assert from 'node:assert/strict';
import { mock } from 'node:test';
import { createAiAudit } from '../static/ai-audit.js';

// Exercise event delegation and stale-response guards without a browser or live data.
const listeners = {}, downloads = [], messages = [], requests = [];
let modal = null, handler;
const result = { innerHTML: '' };
const root = {
  innerHTML: '', classList: { contains: () => true },
  addEventListener: (type, fn) => { listeners[type] = fn; },
  querySelector: selector => selector === 'dialog' ? modal : selector === '#audit-ab-result' ? result : null,
  append: element => { modal = element; },
};
const original = Object.fromEntries(['document', 'MutationObserver', 'FormData', 'location'].map(k => [k, globalThis[k]]));
globalThis.document = {
  getElementById: id => id === 'ai-audit' ? root : { classList: { contains: () => false } },
  createElement: tag => tag === 'a' ? { click() { downloads.at(-1).name = this.download; } } : {
    innerHTML: '', addEventListener() {}, showModal() {}, close() { modal = null; }, remove() { modal = null; },
  },
};
globalThis.MutationObserver = class { observe() {} };
globalThis.FormData = class { constructor(form) { return Object.entries(form.values); } };
globalThis.location = { origin: 'https://team.example' };
mock.method(URL, 'createObjectURL', blob => { downloads.push({ blob }); return 'blob:unit-test'; });
mock.method(URL, 'revokeObjectURL', () => {});
const state = { user: { id: 1, role: 'admin' }, organization: { selected: { id: 1 } } };
const stats = { runs: 20, evaluated: 20, passed: 18, failed: 2, unverified: 0, pass_rate: 90,
  first_pass_rate: 80, coverage_rate: 100, median_retries: 1, median_exit_ms: 60000, median_validation_ms: 50000 };
const proposal = { title: 'Evidence <check>', count: 2, run_ids: [1], category: 'evidence', suggestion: '<script>bad()</script>',
  flow: ['Preserve assertions'], skill_suggestion: 'Read-only skill draft', missing_controls: [], draft: 'Draft only',
  ab_plan: { mode: 'observation-only', evaluation_id: 'example' } };
const trend = { current: stats, previous: stats, direction: 'up', delta_pp: 25, notice: 'Observed only', scope_changed: true,
  series: [{ day: '2026-12-04', ...stats }], previous_series: [{ day: '2026-11-27', ...stats }], improvements: [proposal] };
const ab = { direction: 'up', delta_pp: 25, left_variant: 'A', right_variant: 'B', conclusion: 'Observed',
  left: stats, right: stats, cases: [], excluded: [], regressions: ['CASE-12<script>'] };
const api = async path => {
  requests.push(path);
  if (handler) return handler(path);
  if (path.includes('/insights?')) return trend;
  if (path.endsWith('/experiments')) return { experiments: [{ evaluation_id: 'example', runs: 40, variants: [{ name: 'A', runs: 20 }, { name: 'B', runs: 20 }] }] };
  if (path.includes('/ab?')) return ab;
  if (path.endsWith('/clients')) return { clients: [] };
  if (path.includes('/package?') || path.includes('/cpd-package?')) return { filename: 'plugin.zip', archive_base64: 'UEsDBA==' };
  throw new Error(`Unexpected request: ${path}`);
};
const esc = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const click = async dataset => {
  const button = { dataset, disabled: false };
  await listeners.click({ target: { closest: () => button } });
  assert.equal(button.disabled, false);
};
const submit = (kind, values) => {
  const button = { disabled: false };
  const form = { dataset: { form: kind }, values, isConnected: true, querySelector: () => button };
  return listeners.submit({ preventDefault() {}, target: { closest: () => form } });
};
try {
  const audit = createAiAudit({ api, state, escapeHtml: esc, toast: text => messages.push(text) });
  await audit.load();
  assert.match(root.innerHTML, /证据覆盖率/);
  assert.match(root.innerHTML, /观察到上升/);
  assert.match(root.innerHTML, /两期的模型、环境或出口口径有变化/);
  assert.ok(!root.innerHTML.includes('<script>'));
  await click({ proposal: '0' });
  assert.match(modal.innerHTML, /只读草案/);
  assert.match(modal.innerHTML, /Read-only skill draft/);
  await click({ plan: '0' });
  assert.equal(downloads[0].name, 'ab-observation-plan.json');
  assert.equal(JSON.parse(await downloads[0].blob.text()).mode, 'observation-only');
  await click({ goAb: 'true' });
  assert.equal(modal, null);
  assert.match(root.innerHTML, /已采集评测/);
  await submit('ab', { evaluation_id: 'example', left: 'A', right: 'B' });
  assert.match(result.innerHTML, /发现退化用例/);
  assert.match(result.innerHTML, /CASE-12&lt;script&gt;/);
  const oldResult = result.innerHTML;
  let release;
  handler = () => new Promise(resolve => { release = resolve; });
  const pending = submit('ab', { evaluation_id: 'example', left: 'A', right: 'B' });
  state.organization.selected.id = 2;
  release({ ...ab, conclusion: 'stale team response' });
  await pending;
  assert.equal(result.innerHTML, oldResult);
  handler = null;
  await audit.load();
  await click({ audit: 'clients' });
  assert.match(modal.innerHTML, /https:\/\/team.example\/api\/ai-audit/);
  assert.ok(!modal.innerHTML.includes('name="token"'));
  assert.match(modal.innerHTML, /CPD 本地结果/);
  await submit('package', { collector: 'cpd-local', endpoint: 'https://team.example/api/ai-audit', task_type: 'software' });
  assert.equal(downloads.at(-1).name, 'plugin.zip');
  assert.equal(downloads.at(-1).blob.type, 'application/zip');
  assert.deepEqual([...new Uint8Array(await downloads.at(-1).blob.arrayBuffer())], [80, 75, 3, 4]);
  assert.ok(requests.at(-1).includes('verify_tls=true'));
  assert.ok(requests.at(-1).includes('/cpd-package?'));
  let releasePackage;
  handler = () => new Promise(resolve => { releasePackage = resolve; });
  const lateDownload = submit('package', { endpoint: 'https://team.example/api/ai-audit', task_type: 'software' });
  state.user.id = 2;
  releasePackage({ filename: 'stale.zip', archive_base64: 'UEsDBA==' });
  await lateDownload;
  assert.equal(downloads.length, 2);
  assert.equal(messages.length, 1);
  console.log('AI audit UI: trend, escaping, proposal export, A/B regression, package bytes, TLS default and stale identity guards passed');
} finally {
  mock.restoreAll();
  for (const [key, value] of Object.entries(original)) {
    if (value === undefined) delete globalThis[key]; else globalThis[key] = value;
  }
}
