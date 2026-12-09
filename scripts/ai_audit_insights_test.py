"""Pure-data analytics and credential-free package tests; no deployed database."""
import base64
import datetime as dt
import io
import json
import sys
import tarfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from team_loop.ai_audit import exit_outcome
from team_loop.ai_audit_insights import ab_compare, experiments, insights, metrics
from team_loop.ai_audit_package import onboarding_package
from team_loop.common import AppError

NOW = dt.datetime(2026, 12, 4, 12, tzinfo=dt.timezone.utc)


def sample(key=1, failed=False, age=1, variant='A'):
    report = dict(suite_version='suite', passed=int(not failed), failed=int(failed), not_run=0, skipped=0,
                  cases=[dict(id='target', status='failed' if failed else 'passed', expected='one', actual='two' if failed else 'one')])
    check = dict(candidate_id='a'*64, after_candidate_id='a'*64, unchanged=True, exit_code=int(failed), report=report)
    return dict(id=key, updated_at=NOW.isoformat(), policy=dict(suite_version='suite', case_ids=['target'], required_checks=['test']),
                state=dict(candidate_id='a'*64, checks={'test': check}, started_at=(NOW-dt.timedelta(days=age)).isoformat(),
                           evaluation_id='exp', case_id='case1', variant=variant, skills_version=variant,
                           baseline_commit='base', environment_id='local', model_version='fixed', dataset_split='holdout'))


class AnalyticsTests(unittest.TestCase):
    def test_unknown_not_failure(self):
        for change in ('snapshot', 'suite', 'case', 'skipped', 'assertion', 'skill'):
            run = sample()
            state = run['state']
            report = state['checks']['test']['report']
            if change == 'snapshot':
                state['candidate_id'] = 'b'*64
            elif change == 'suite':
                report['suite_version'] = 'other'
            elif change == 'case':
                run['policy']['case_ids'].append('missing')
            elif change == 'skipped':
                report.update(passed=0, skipped=1)
                report['cases'][0]['status'] = 'skipped'
            elif change == 'assertion':
                report['cases'][0]['actual'] = ''
            else:
                state['capability_sequence'] = 99
            self.assertEqual(exit_outcome(state, run['policy']), 'unverified', change)
            self.assertFalse(metrics(run)['evaluated'])
        self.assertEqual(exit_outcome(sample(failed=True)['state'], sample()['policy']), 'failed')

    def test_missing_report_is_not_quality_failure(self):
        run = sample()
        run['state']['checks']['test'].pop('report')
        result = insights([run], now=NOW)
        self.assertEqual(result['current']['unverified'], 1)
        self.assertEqual([p['key'] for p in result['improvements']], ['report_missing'])
        self.assertEqual(result['improvements'][0]['category'], 'evidence')

    def test_directions_and_coverage(self):
        for improved in (True, False):
            runs = [sample(i, failed=not improved, age=1) for i in range(10)]
            runs += [sample(i+10, failed=improved, age=8) for i in range(10)]
            result = insights(runs, now=NOW)
            self.assertEqual(result['direction'], 'up' if improved else 'down')
            self.assertEqual(len(result['previous_series']), 7)
            self.assertEqual(result['current']['coverage_rate'], 100)
            self.assertEqual(result['current']['failed'], 0 if improved else 10)
        self.assertEqual(insights([sample()], now=NOW)['direction'], 'insufficient')

    def test_stale_failures_do_not_produce_quality_advice(self):
        run = sample(failed=True)
        run['state']['candidate_id'] = 'b'*64
        result = insights([run], now=NOW)
        self.assertEqual([p['key'] for p in result['improvements']], ['evidence_missing'])
        p = result['improvements'][0]
        self.assertEqual(p['count'], 1)
        self.assertEqual(p['ab_plan']['mode'], 'observation-only')
        self.assertTrue(p['flow'] and p['skill_suggestion'])
        self.assertIn('不会修改', p['draft'])

    def test_ab_direction_and_regressions(self):
        left = [sample(i, variant='A') for i in range(10)]
        right = [sample(i+10, failed=True, variant='B') for i in range(10)]
        result = ab_compare(left+right, 'exp', 'A', 'B')
        self.assertTrue(result['comparable'])
        self.assertEqual(result['direction'], 'down')
        self.assertEqual(result['regressions'], ['case1'])
        self.assertEqual(result['delta_pp'], -100)
        right[0]['state']['model_version'] = 'changed'
        result = ab_compare(left+right, 'exp', 'A', 'B')
        self.assertEqual(len(result['excluded']), 2)
        self.assertEqual(result['direction'], 'insufficient')
        self.assertEqual(len(experiments(left+right)[0]['variants']), 2)

    def test_package_contents_and_security(self):
        result = onboarding_package('https://team.example/api/ai-audit')
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(result['archive_base64']))) as bundle:
            names = bundle.namelist()
            self.assertFalse(any('tests/' in n or '.pem' in n or '..' in n for n in names))
            config = json.loads(bundle.read('setup/examples/teammeeting-auto.json'))
            self.assertEqual(config['endpoint'], 'https://team.example/api/ai-audit')
            self.assertTrue(config['tlsRejectUnauthorized'])
            self.assertNotIn('token', config)
            with tarfile.open(fileobj=io.BytesIO(bundle.read(next(n for n in names if n.endswith('.tgz'))))) as package:
                self.assertIn('package/src/index.mjs', package.getnames())
        for invalid in ('http://team.example/api/ai-audit', 'https://a:b@team.example/api/ai-audit', 'file:///api/ai-audit', 'https://team.example/api/ai-audit?token=secret', 'https://[bad/api/ai-audit', 'https://team.example:bad/api/ai-audit', 'https://team.example:99999/api/ai-audit'):
            with self.assertRaises(AppError):
                onboarding_package(invalid)


if __name__ == '__main__':
    unittest.main()
