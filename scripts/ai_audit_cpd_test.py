"""CPD files -> durable queue -> real TeamMeeting HTTP -> projections; temporary files only."""
import base64
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import shutil
import sys
import tempfile
import time
import zipfile
from urllib.error import URLError, HTTPError
from forum_smoke_test import start_server, login, request_json

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix='cpd-team-audit-') as directory:
        root = Path(directory)
        os.environ.update(TEAM_LOOP_DATA_DIR=str(root/'team'), TEAM_LOOP_DB_PATH=str(root/'team.db'),
                          TEAM_LOOP_BACKUP_DIR=str(root/'backup'), TEAM_LOOP_ENV='gray', USERNAME='Y00015916')
        sys.path.insert(0, str(ROOT))
        import server as app
        from team_loop.ai_audit import validate_event
        spec = importlib.util.spec_from_file_location('cpd_reporter', ROOT/'plugins/cpd-team-audit/reporter.py')
        reporter = importlib.util.module_from_spec(spec); spec.loader.exec_module(reporter)
        app.init_db(); app.init_db()
        with app.connect() as conn:
            conn.execute("UPDATE users SET employee_id='y00015916' WHERE username='admin'")
        platform = root/'cpd'; data = platform/'data'; folder = data/'workflows/1/0123456789abcdef'
        now = time.time()
        state = {'baseline': 'a'*40, 'tested': 'b'*64, 'cpd': '/PRIVATE/PATH',
                 'wordReview': {'notes':'SECRET-NOTES'}, 'stages': {}}
        for name, skill in zip(reporter.STAGES, ('wd2md','cpd-development','package-deployment')):
            node_dir = folder/name; node_dir.mkdir(parents=True)
            state['stages'][name] = dict(status='done', skill=skill, prompt='SECRET-PROMPT',
                answers=[{'answer':'SECRET-ANSWER'}], pipeline={'package':[['echo','SECRET-COMMAND']]},
                attempts=[dict(started=now-30, ended=now-20, status='done', log='run-secret.log', tokens=10)])
            (node_dir/'agent.log').write_text('SECRET-RAW-LOG')
            (node_dir/'run-secret.log').write_text('SECRET-OLD-LOG')
            skill_dir = platform/'skills'/skill; skill_dir.mkdir(parents=True)
            (skill_dir/'SKILL.md').write_text('SECRET-SKILL-CONTENT')
        (folder/'release/cpd-delivery.zip').write_bytes(b'LOCAL-DELIVERY')
        (folder/'word/requirements.md').write_text('SECRET-DOCUMENT')
        save = lambda: (folder/'state.json').write_text(json.dumps(state))
        save()
        # Optional actual upstream compatibility: use its serializer, not a translated state format.
        if '--cpd-source' in sys.argv:
            source = Path(sys.argv[sys.argv.index('--cpd-source')+1]).resolve()
            sys.path.insert(0, str(source))
            from workflow_runtime import Workflow
            real = Workflow.fresh()
            assert tuple(real['stages']) == reporter.STAGES
            Workflow.store(folder, state)
        original = {str(p.relative_to(platform)): p.read_bytes() for p in platform.rglob('*') if p.is_file()}
        http, thread = start_server(app.Handler)
        base = 'http://127.0.0.1:'+str(http.server_port)
        admin, user = login(base,'admin','admin123'), login(base,'user','user123')
        config = dict(platform_root=str(platform), endpoint=base+'/api/ai-audit')
        collect = reporter.Reporter(config, root/'cache')
        api = lambda path, who=admin: request_json(who, base+'/api/ai-audit/'+path)
        try:
            collect.enroll()
            assert collect.scan() == {'changed':1,'skipped':0}
            queued = collect.db.execute('SELECT payload FROM queue ORDER BY sequence').fetchall()
            payload = '\n'.join(row[0] for row in queued)
            assert len(queued)==2 and 'SECRET' not in payload and '/PRIVATE' not in payload
            assert collect.scan()['changed']==0
            assert collect.flush()==2
            first = api('runs')['runs'][0]; key=first['id']
            assert first['cpd_result']['outcome']=='completed' and first['cpd_result']['tokens']==30
            assert first['exit_outcome']=='unverified' and not first['state'].get('checks')
            stats=api('insights?days=7')
            assert stats['cpd']['completed']==1 and stats['current']['evaluated']==0
            assert any(v['title']=='CPD 本地结果缺少逐用例报告' for v in stats['improvements'])
            assert api('runs/'+str(key))['events'][0]['source_ip']=='127.0.0.1'
            request_json(user,base+'/api/ai-audit/runs',expected=403)
            assert {str(p.relative_to(platform)):p.read_bytes() for p in platform.rglob('*') if p.is_file()}==original
            # Malformed or concurrently replaced source must retain checkpoint and queue.
            (folder/'state.json').write_text('{')
            assert collect.scan()=={'changed':0,'skipped':1}
            save()
            assert collect.scan()['changed']==0
            # Failure, re-run and altered artifacts update the same workflow; no fake check events.
            state['stages']['release']['status']='failed';save()
            assert collect.scan()['changed']==1
            realpost=collect.post
            collect.post=lambda *a,**kw: {}
            try:
                collect.flush();raise AssertionError('Missing ACK accepted')
            except ValueError:pass
            assert collect.db.execute('SELECT COUNT(*) FROM queue').fetchone()[0]==1
            collect.post=realpost
            collect.flush()
            assert api('runs')['runs'][0]['cpd_result']['outcome']=='failed'
            state['stages']['release']['status']='done'
            state['stages']['release']['attempts'].append(dict(started=now-10,ended=now,status='done',tokens=None))
            save(); collect.scan()
            collect.db.close()
            collect=reporter.Reporter(config,root/'cache')
            realpost=collect.post
            assert collect.scan()['changed']==0 and collect.flush()==1
            latest=api('runs')['runs'][0]
            assert latest['id']==key and latest['cpd_result']['tokens_partial']
            # Old immutable event replay is acknowledged without changing latest projection.
            replay=json.loads(queued[-1][0])
            assert collect.post('events',{'events':[replay]})['accepted_ids']==[replay['event_id']]
            assert api('runs')['runs'][0]['cpd_result']['attempts']==4
            # Unknown nested data is removed by the server allowlist.
            snap=copy.deepcopy(replay);snap['data']['prompt']='SECRET';snap['data']['stages'][0]['password']='SECRET'
            clean=validate_event(snap)
            assert 'SECRET' not in json.dumps(clean)
            # A symlink in the observed tree is rejected, never read or uploaded.
            target=folder/'word/requirements.md';target.unlink();target.symlink_to(root/'private.md')
            (root/'private.md').write_text('SECRET-OUTSIDE')
            assert collect.scan()['skipped']==1
            target.unlink();target.write_text('SECRET-DOCUMENT')
            # Existing identity collects offline; no acknowledgement deletes queued events.
            state['stages']['develop']['status']='failed';save()
            collect.post=lambda *a,**kw: (_ for _ in ()).throw(URLError('offline'))
            try:collect.cycle();raise AssertionError('Offline unexpectedly succeeded')
            except URLError:pass
            assert collect.db.execute('SELECT COUNT(*) FROM queue').fetchone()[0]==1
            collect.post=realpost
            # realpost was bound to the previous instance; use class method on the reopened reporter.
            collect.post=reporter.Reporter.post.__get__(collect)
            collect.cycle()
            assert api('health')['clients'][0]['health']['version']==reporter.VERSION
            # Checkpoint + event enqueue roll back together if an interruption occurs between them.
            second=data/'workflows/2/fedcba9876543210';second.mkdir(parents=True)
            (second/'state.json').write_text(json.dumps(state))
            count=collect.db.execute('SELECT COUNT(*) FROM queue').fetchone()[0]
            realemit=collect.emit
            def interrupted(run,kind,data,timestamp=None):
                if run.startswith('2-') and kind=='cpd.workflow.snapshot':
                    raise ValueError('simulated interruption')
                return realemit(run,kind,data,timestamp)
            collect.emit=interrupted
            assert collect.scan()['skipped']==1
            assert collect.db.execute('SELECT COUNT(*) FROM queue').fetchone()[0]==count
            assert not collect.db.execute("SELECT 1 FROM runs WHERE key LIKE '2-%'").fetchone()
            collect.emit=realemit
            assert collect.scan()['changed']==1
            collect.flush()
            assert len(api('runs')['runs'])==2
            shutil.rmtree(second.parent)
            # Reassigning an existing run to a different external workflow is rejected atomically.
            conflict=copy.deepcopy(replay);conflict['event_id']='cpd-conflict';conflict['local_sequence']=10000
            conflict['data']['profile_id']='3'
            try:collect.post('events',{'events':[conflict]});raise AssertionError('Rebound workflow accepted')
            except HTTPError as error:assert error.code==409
            # The onboarding ZIP contains code+public config, no local identities or source content.
            package=api('cpd-package?endpoint='+base+'/api/ai-audit')
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(package['archive_base64']))) as z:
                connection=json.loads(z.read('connection.json'))
                assert connection['collector']=='cpd-local' and connection['tlsRejectUnauthorized'] is True
                assert 'device_token' not in connection and 'platform_root' not in connection
                assert 'reporter.py' in z.namelist()
            # Cache binding cannot change identities. Restoring env permits ordinary continued collection.
            os.environ['USERNAME']='other-employee'
            try:reporter.Reporter(config,root/'cache');raise AssertionError('Cache was rebound')
            except ValueError:pass
            os.environ['USERNAME']='y00015916'
            with app.connect() as conn:
                assert conn.execute('PRAGMA quick_check').fetchone()[0]=='ok'
            print('CPD PASS: local schema, readonly privacy, atomic checkpoint, dedup, restart/offline ACK, identity binding, IP, scoped dashboard and public onboarding ZIP')
        finally:
            collect.db.close();http.shutdown();http.server_close();thread.join(5)


if __name__=='__main__':main()
