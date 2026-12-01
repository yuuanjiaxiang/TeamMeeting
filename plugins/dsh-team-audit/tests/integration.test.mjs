import test from 'node:test';
import assert from 'node:assert/strict';
import { testSummary } from '../bin/audit-run.mjs';

test('per-case evidence is retained and duplicate IDs are rejected', () => {
  const report={suite_version:'v1',passed:1,failed:0,not_run:0,skipped:0,cases:[{id:'EH-1',status:'passed',expected:'one',actual:'one',secret:'not uploaded'}]};
  const summary=testSummary(report);
  assert.equal(summary.cases.length,1);
  assert.equal(summary.cases[0].secret,undefined);
  assert.throws(()=>testSummary({...report,passed:2,cases:[report.cases[0],report.cases[0]]}));
  assert.throws(()=>testSummary({...report,passed:2}));
  assert.throws(()=>testSummary({...report,cases:[{...report.cases[0],status:'unknown'}]}));
});
