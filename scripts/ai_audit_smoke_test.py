"""Isolated HTTP tests; never reads or writes the deployed database."""
import copy
import json
import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import build_opener
from forum_smoke_test import start_server, login, request_json


def main():
    with tempfile.TemporaryDirectory(prefix='ai-audit-') as folder:
        os.environ.update(TEAM_LOOP_DATA_DIR=folder, TEAM_LOOP_DB_PATH=str(Path(folder) / 'test.db'), TEAM_LOOP_BACKUP_DIR=str(Path(folder) / 'backups'), TEAM_LOOP_ENV='gray')
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import server as app
        app.init_db()
        app.init_db()
        server, thread = start_server(app.Handler)
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            admin = login(base, 'admin', 'admin123')
            user = login(base, 'user', 'user123')
            api = lambda path, method='GET', data=None, expected=200, who=admin: request_json(who, base + '/api/ai-audit/' + path, method, data, expected)
            api('runs', expected=401, who=build_opener())
            api('runs', expected=403, who=user)
            with app.connect() as conn:conn.execute("UPDATE users SET employee_id='test-admin' WHERE username='admin'")
            registration=build_opener();registration.addheaders=[('X-Team-Audit-Protocol','2')]
            client = api('api/enroll','POST',{'employee_id':'test-admin','device_id':'device','device_token':'c'*64,'label':'test device'},who=registration)
            client['token']='c'*64
            collector = build_opener()
            collector.addheaders = [('X-Team-Audit-Protocol','2'),('Authorization', 'Bearer ' + client['token'])]
            def event(seq, kind, data, proof='tool'):
                return dict(schema_version=1, event_id=f'e{seq}', client_id='device', member_id=client['member_id'], task_id='EH-1', run_id='run-1', time='2026-11-30T10:00:00Z', local_sequence=seq, type=kind, evidence=proof, data=data)
            def ingest(events, expected=200):
                return api('api/events', 'POST', {'events': events}, expected, collector)
            start = event(1, 'task.started', {'title': 'EH duplicate fix', 'evaluation_id': 'EH-suite', 'case_id': 'EH-1', 'variant': 'v2'}, 'self_report')
            ingest([event(2, 'task.progress', {'stage': 'validation', 'blocker': '', 'next_step': 'review'}, 'self_report'), start])
            run = api('runs')['runs'][0]
            key = run['id']
            assert not api(f'compare?left={key}&right={key}')['comparable']
            assert run['stage'] == 'validation'
            assert ingest([start])['accepted_ids'] == ['e1']
            ingest([{**start, 'data': {'title': 'changed'}}], 409)
            ingest([{**start, 'event_id': 'different'}], 409)
            ingest([event(3, 'review.recorded', {})], 400)
            ingest([{**event(3, 'agent.status', {}), 'member_id': '999'}], 403)
            candidate = 'a' * 64
            def check(kind):
                return dict(kind=kind, candidate_id=candidate, after_candidate_id=candidate, unchanged=True, exit_code=0, result='passed')
            report = {'suite_version': 'fixed-v1', 'passed': 1, 'failed': 0, 'not_run': 0, 'skipped': 0, 'cases': [{'id': 'EH-1', 'status': 'passed', 'expected': 'one error per event', 'actual': 'one error per event'}]}
            ingest([event(3, 'candidate.snapshot', {'candidate_id': candidate, 'commit_sha': 'abc', 'complete': True}), event(4, 'check.completed', check('build')), event(5, 'check.completed', check('deploy')), event(6, 'check.completed', {**check('test'), 'report': report})])
            run = api(f'runs/{key}')['run']
            review = dict(revision=run['revision'], candidate_id=candidate, outcome='accepted', note='checked evidence', scope_confirmed=True, environment_confirmed=True)
            api(f'runs/{key}/review', 'POST', review, 409)
            api(f'runs/{key}/policy', 'PATCH', {'revision': run['revision'], 'suite_version': 'fixed-v1', 'case_ids': ['EH-1'], 'scope': 'src/eh only', 'baseline': 'baseline reproduces duplicate'})
            run = api(f'runs/{key}')['run']
            assert run['status'] == 'ready', run
            review['revision'] = run['revision']
            api(f'runs/{key}/review', 'POST', {**review, 'scope_confirmed': False}, 400)
            api(f'runs/{key}/review', 'POST', review)
            assert api(f'runs/{key}')['run']['status'] == 'accepted'
            # Repeated unchanged snapshots do not invalidate human review.
            ingest([event(7, 'candidate.snapshot', {'candidate_id': candidate, 'complete': True})])
            assert api(f'runs/{key}')['run']['status'] == 'accepted'
            ingest([event(8, 'check.completed', {**check('test'), 'exit_code': 1, 'report': report})])
            assert api(f'runs/{key}')['run']['status'] == 'stale'
            api(f'runs/{key}/review', 'POST', review, 409)
            # Malformed batched data must not partially commit.
            bad = copy.deepcopy(report)
            bad['cases'][0]['status'] = 'failed'
            ingest([event(9, 'agent.status', {}), event(10, 'check.completed', {**check('test'), 'report': bad})], 400)
            with app.connect() as conn:
                assert conn.execute('SELECT COUNT(*) FROM ai_audit_events WHERE sequence=9').fetchone()[0] == 0
                conn.execute("UPDATE module_permissions SET can_view=1,can_create=1,can_edit=1,can_delete=1 WHERE module_key='ai-audit' AND user_type_key='default'")
            assert api('runs', who=user)['runs'] == []
            api(f'runs/{key}', expected=404, who=user)
            with app.connect() as conn:
                home = conn.execute("SELECT org_unit_id FROM users WHERE username='admin'").fetchone()[0]
                other = next(unit['path'] for unit in app.organization_rows(conn) if unit['id'] != home)
            admin.addheaders = [('X-Team-Org-Path', other)]
            assert api('runs')['runs'] == []
            api(f'runs/{key}', expected=404)
            admin.addheaders = []
            # Concurrent duplicate retries insert exactly one event.
            duplicate = event(11, 'agent.status', {'status': 'idle'})
            with ThreadPoolExecutor(max_workers=8) as pool:
                assert all(r['accepted_ids'] == ['e11'] for r in pool.map(lambda _: ingest([duplicate]), range(16)))
            with app.connect() as conn:
                assert conn.execute('SELECT COUNT(*) FROM ai_audit_events WHERE event_id=\'e11\'').fetchone()[0] == 1
            api(f"clients/{client['id']}", 'DELETE')
            ingest([event(12, 'agent.status', {})], 401)
            print('AI audit: migration, ACLs, identity, dedup, atomicity, order, version gates, review invalidation, org isolation, concurrency and revocation OK')
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)


if __name__ == '__main__':
    main()
