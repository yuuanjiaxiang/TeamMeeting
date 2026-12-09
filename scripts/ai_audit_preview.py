"""Disposable loopback-only UI preview, independent of the production database."""
import argparse
import datetime as dt
import hashlib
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
    parser.add_argument('--cpd-demo', action='store_true', help='Add a synthetic CPD local result')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='team-loop-audit-preview-') as folder:
        os.environ.update(TEAM_LOOP_DATA_DIR=folder, TEAM_LOOP_DB_PATH=str(Path(folder)/'preview.db'), TEAM_LOOP_BACKUP_DIR=str(Path(folder)/'backups'), TEAM_LOOP_ENV='gray')
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import server as app
        from http.server import ThreadingHTTPServer
        app.init_db()
        # Windows SO_REUSEADDR permits two listeners and can seed the wrong instance.
        ThreadingHTTPServer.allow_reuse_address = False
        server = ThreadingHTTPServer(('127.0.0.1', args.port), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{args.port}'
        admin = login(base, 'admin', 'admin123')
        request_json(admin,base+'/api/ai-audit/templates','POST',dict(task_type='software',version=0,suite_version='demo-v1',case_ids=['TARGET','REGRESSION','BOUNDARY'],required_checks=['build','deploy','test']))
        with app.connect() as conn:conn.execute("UPDATE users SET employee_id='preview-admin' WHERE username='admin'")
        registration=build_opener();registration.addheaders=[('X-Team-Audit-Protocol','2')]
        client = request_json(registration,base+'/api/ai-audit/api/enroll','POST',{'employee_id':'preview-admin','device_id':'preview','device_token':'d'*64,'label':'Disposable preview'})
        client['token']='d'*64
        collector = build_opener()
        collector.addheaders = [('X-Team-Audit-Protocol','2'),('Authorization', 'Bearer '+client['token'])]
        seq = 0
        scenarios = {}
        now = dt.datetime.now(dt.timezone.utc)
        titles = ['EH 错误信息重复修复', '排班冲突检测', '会议纪要格式校验', '早例会风险筛选', '团队图片权限回归', '并发事件幂等校验']
        for index in range(56):
            variant = 'A' if index < 28 else 'B'
            case = index % 28
            run = f'demo-{index + 1:02d}'
            scenario = ('failed' if case % (3 if variant == 'A' else 11) == 0 else 'ready') if case < 20 else ('blocked','development','stale','missing')[case % 4]
            scenarios[run] = scenario
            started = now - dt.timedelta(days=(8 if variant == 'A' else 1) + case % 6)
            events = []
            def event(kind, data, evidence='tool'):
                nonlocal seq
                seq += 1
                stamp = started + dt.timedelta(minutes=len(events) * 3)
                events.append(dict(schema_version=1,event_id=f'demo-{seq}',client_id='preview',member_id=client['member_id'],task_id=f'TASK-{case + 1:02d}',run_id=run,time=stamp.isoformat(),local_sequence=seq,type=kind,evidence=evidence,data=data))
            event('task.started', dict(title='[DEMO] ' + titles[case % len(titles)],evaluation_id='demo-regression' if case < 20 else '',case_id=f'CASE-{case + 1:02d}',variant=variant,rules_version='fixed-v1',skills_version=variant,baseline_commit='baseline-001',environment_id='SIL-A',model_version='model-fixed',dataset_split='holdout'),'self_report')
            event('task.progress',dict(stage='validation',next_step='核对独立验收证据',blocker=''),'self_report')
            candidate = hashlib.sha256(run.encode()).hexdigest()
            event('candidate.snapshot',dict(candidate_id=candidate,commit_sha=variant,complete=True))
            for kind in ('build','deploy','test'):
                if scenario in ('blocked', 'development'):
                    break
                data=dict(kind=kind,candidate_id=candidate,after_candidate_id=candidate,unchanged=True,exit_code=0,result='passed',duration_ms=1200 + index * 110)
                if kind=='test':
                    failed = scenario == 'failed'
                    data['report']=dict(suite_version='demo-v1',passed=3-int(failed),failed=int(failed),not_run=0,skipped=0,cases=[dict(id=key,status='failed' if failed and key=='TARGET' else 'passed',expected='目标断言及相邻回归符合约定',actual='[模拟] 断言不匹配' if failed and key=='TARGET' else '[模拟] 断言通过') for key in ('TARGET','REGRESSION','BOUNDARY')])
                    data['exit_code']=int(failed)
                    data['result']='not_passed' if failed else 'passed'
                    if scenario == 'missing':
                        data.pop('report')
                        data['report_error']='[模拟] 验证命令成功，但未提供逐用例报告'
                event('check.completed',data)
            if scenario in ('blocked', 'development'):
                event('task.progress',dict(stage=scenario,blocker='[模拟] 等待隔离环境恢复' if scenario=='blocked' else '',next_step='补齐运行证据后重新验收'),'self_report')
            request_json(collector, base+'/api/ai-audit/api/events', 'POST', {'events':events})
        runs = [r for page in (1,2) for r in request_json(admin, base+f'/api/ai-audit/runs?page={page}')['runs']]
        for r in runs:
            scenario = scenarios[r['run_id']]
            if scenario == 'stale':
                current = request_json(admin,base+f"/api/ai-audit/runs/{r['id']}")['run']
                request_json(admin,base+f"/api/ai-audit/runs/{r['id']}/review",'POST',dict(revision=current['revision'],candidate_id=current['state']['candidate_id'],outcome='accepted',note='[模拟人工验收] 仅供演示，不代表真实质量结论',scope_confirmed=True,environment_confirmed=True))
                seq += 1
                request_json(collector,base+'/api/ai-audit/api/events','POST',{'events':[dict(schema_version=1,event_id=f'demo-{seq}',client_id='preview',member_id=client['member_id'],task_id=r['task_id'],run_id=r['run_id'],time=now.isoformat(),local_sequence=seq,type='candidate.snapshot',evidence='tool',data=dict(candidate_id=hashlib.sha256((r['run_id']+'changed').encode()).hexdigest(),complete=True))]})
        request_json(collector,base+'/api/ai-audit/api/heartbeat','POST',dict(pending=0,version='0.4.1-demo',last_error=''))
        if args.cpd_demo:
            from team_loop.ai_audit_cpd import STAGES
            nodes = [dict(name=name,status='done',skill=skill,skill_sha256='c'*64,attempts=1,
                          completed_attempts=1,failed_attempts=0,duration_ms=60000,tokens=120,token_attempts=1,
                          started_at=now.isoformat(),ended_at=now.isoformat(),artifacts=[]) for name,skill in
                     zip(STAGES, ('wd2md','cpd-development','package-deployment'))]
            nodes[-1]['artifacts']=[dict(name='cpd-delivery.zip',size=100,sha256='d'*64)]
            snapshot=dict(source='cpd-local',profile_id='1',workflow_id='0123456789abcdef',baseline_commit='a'*40,
                          tested_candidate='b'*64,delivery_commit='',stages=nodes)
            extra=[]
            for kind,data in [('task.started',dict(title='[DEMO] CPD local result',task_type='software')),
                              ('cpd.workflow.snapshot',snapshot)]:
                seq+=1
                extra.append(dict(schema_version=1,event_id='demo-cpd-'+str(seq),client_id='preview',member_id=client['member_id'],
                                  task_id='CPD-demo',run_id='cpd-demo',time=now.isoformat(),local_sequence=seq,
                                  type=kind,evidence='observed',data=data))
            request_json(collector,base+'/api/ai-audit/api/events','POST',{'events':extra})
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
