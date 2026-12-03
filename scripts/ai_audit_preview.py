"""Disposable loopback-only UI preview, independent of the production database."""
import argparse
import datetime as dt
import os
import sys
import tempfile
import threading
from pathlib import Path
from urllib.request import build_opener
from forum_smoke_test import login, request_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8010)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='team-loop-audit-preview-') as folder:
        os.environ.update(TEAM_LOOP_DATA_DIR=folder, TEAM_LOOP_DB_PATH=str(Path(folder)/'preview.db'), TEAM_LOOP_BACKUP_DIR=str(Path(folder)/'backups'), TEAM_LOOP_ENV='gray')
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import server as app
        from http.server import ThreadingHTTPServer
        app.init_db()
        server = ThreadingHTTPServer(('127.0.0.1', args.port), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{args.port}'
        admin = login(base, 'admin', 'admin123')
        with app.connect() as conn:conn.execute("UPDATE users SET employee_id='preview-admin' WHERE username='admin'")
        registration=build_opener();registration.addheaders=[('X-Team-Audit-Protocol','2')]
        client = request_json(registration,base+'/api/ai-audit/api/enroll','POST',{'employee_id':'preview-admin','device_id':'preview','device_token':'d'*64,'label':'Disposable preview'})
        client['token']='d'*64
        collector = build_opener()
        collector.addheaders = [('X-Team-Audit-Protocol','2'),('Authorization', 'Bearer '+client['token'])]
        seq = 0
        for run, variant in [('demo-old','v1'),('demo-new','v2')]:
            events = []
            def event(kind, data, evidence='tool'):
                nonlocal seq
                seq += 1
                events.append(dict(schema_version=1,event_id=f'demo-{seq}',client_id='preview',member_id=client['member_id'],task_id='EH-001',run_id=run,time=dt.datetime.now(dt.timezone.utc).isoformat(),local_sequence=seq,type=kind,evidence=evidence,data=data))
            event('task.started', dict(title='[DEMO] EH 错误信息重复修复',evaluation_id='EH-regression',case_id='EH-001',variant=variant,rules_version=variant,skills_version=variant,baseline_commit='baseline-001',environment_id='SIL-A',model_version='model-fixed',dataset_split='holdout'),'self_report')
            event('task.progress',dict(stage='validation',next_step='核对独立验收证据',blocker=''),'self_report')
            candidate = ('a' if variant=='v1' else 'b')*64
            event('candidate.snapshot',dict(candidate_id=candidate,commit_sha=variant,complete=True))
            for kind in ('build','deploy','test'):
                data=dict(kind=kind,candidate_id=candidate,after_candidate_id=candidate,unchanged=True,exit_code=0,result='passed')
                if kind=='test':
                    data['report']=dict(suite_version='eh-v1',passed=int(variant=='v2'),failed=int(variant=='v1'),not_run=0,skipped=0,cases=[dict(id='EH-001',status='passed' if variant=='v2' else 'failed',expected='同一故障仅一次上报',actual='观察到一次上报' if variant=='v2' else '观察到重复上报')])
                    data['exit_code']=int(variant=='v1')
                event('check.completed',data)
            request_json(collector, base+'/api/ai-audit/api/events', 'POST', {'events':events})
        for r in request_json(admin, base+'/api/ai-audit/runs')['runs']:
            request_json(admin,base+f"/api/ai-audit/runs/{r['id']}/policy",'PATCH',dict(revision=r['revision'],suite_version='eh-v1',case_ids=['EH-001'],scope='仅允许修改 EH 模块，禁止修改验收脚本',baseline='固定基线可复现同一故障重复上报'))
        print(f'Isolated preview: {base}/org/ess?view=ai-audit (admin / admin123)', flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)


if __name__ == '__main__':
    main()
