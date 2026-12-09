"""Evidence analytics + exact-team HTTP regression; temporary databases only."""
import copy
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.request import build_opener
from forum_smoke_test import start_server, login, request_json


def main():
    with tempfile.TemporaryDirectory(prefix='audit-v3-') as folder:
        os.environ.update(TEAM_LOOP_DATA_DIR=folder, TEAM_LOOP_DB_PATH=str(Path(folder)/'test.db'), TEAM_LOOP_BACKUP_DIR=str(Path(folder)/'backups'), TEAM_LOOP_ENV='gray')
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import server as app
        from team_loop.ai_audit import project, gate
        from team_loop.ai_audit_insights import insights, ab_compare
        app.init_db(); app.init_db()
        http, thread = start_server(app.Handler)
        base = f'http://127.0.0.1:{http.server_port}/api/ai-audit/'
        admin, user = login(base.split('/api/')[0], 'admin', 'admin123'), login(base.split('/api/')[0], 'user', 'user123')
        def api(path, method='GET', body=None, expected=200, who=None):
            return request_json(who or admin, base+path, method, body, expected)
        try:
            with app.connect() as conn:conn.execute("UPDATE users SET employee_id='test-admin' WHERE username='admin'")
            registration=build_opener();registration.addheaders=[('X-Team-Audit-Protocol','2')]
            c = api('api/enroll','POST',{'employee_id':'test-admin','device_id':'device','device_token':'c'*64,'label':'test device'},who=registration)
            c['token']='c'*64
            collector = build_opener(); collector.addheaders=[('X-Team-Audit-Protocol','2'),('Authorization','Bearer '+c['token'])]
            api('api/heartbeat', 'POST', {'pending':3, 'version':'0.3.0', 'last_error':''}, who=collector)
            assert api('health')['clients'][0]['health']['pending']==3
            assert 'token_hash' not in json.dumps(api('health'))
            api('api/heartbeat', 'POST', {'pending':-1}, 400, collector)
            api('api/heartbeat', 'POST', {'pending':1}, 426, build_opener())
            assert api('templates')['templates'][1]['required_checks']==['test']
            policy=dict(task_type='document',version=0,suite_version='doc-v1',case_ids=['DOC-1'],required_checks=['test'])
            api('templates','POST',policy)
            api('templates','POST',policy,409)
            seq=0
            def event(run,kind,data,proof='tool'):
                nonlocal seq
                seq+=1
                return dict(schema_version=1,event_id='v3-'+str(seq),client_id='v3',member_id=c['member_id'],task_id=run,run_id=run,time=dt.datetime.now(dt.timezone.utc).isoformat(),local_sequence=seq,type=kind,evidence=proof,data=data)
            candidate='a'*64
            for variant,fail in [('A',True),('B',False)]:
                start=event(variant,'task.started',dict(title='[TEST] document',task_type='document',evaluation_id='doc-eval',case_id='DOC-1',variant=variant,skills_version='skill-'+variant,baseline_commit='same-baseline',environment_id='same-env',model_version='same-model',dataset_split='holdout'),'self_report')
                baseline=event(variant,'candidate.snapshot',dict(candidate_id='b'*64,complete=True))
                snap=event(variant,'candidate.snapshot',dict(candidate_id=candidate,complete=True))
                report=dict(suite_version='doc-v1',passed=int(not fail),failed=int(fail),not_run=0,skipped=0,cases=[dict(id='DOC-1',status='failed' if fail else 'passed',expected='valid links',actual='broken' if fail else 'valid')])
                check=event(variant,'check.completed',dict(kind='test',candidate_id=candidate,after_candidate_id=candidate,unchanged=True,exit_code=int(fail),duration_ms=1200,report=report,result='not_passed' if fail else 'passed'))
                api('api/events','POST',{'events':[check,start,baseline,snap]},who=collector)
            runs=api('runs')['runs']; new=next(r for r in runs if r['state']['variant']=='B')
            experiments=api('experiments')['experiments']
            assert experiments[0]['evaluation_id']=='doc-eval' and len(experiments[0]['variants'])==2
            package=api('package?endpoint=https%3A%2F%2Fexample.com%2Fapi%2Fai-audit')
            assert package['filename'].endswith('.zip') and package['archive_base64']
            old=next(r for r in runs if r['state']['variant']=='A')
            assert new['exit_status']=='passed' and new['status']=='ready'
            assert not new['review'] and new['policy']['required_checks']==['test']
            assert old['exit_status']=='incomplete'
            summary=api('insights?days=7&task_type=document')
            assert summary['current']['evaluated']==2 and summary['current']['pass_rate']==50
            assert summary['current']['first_pass_rate']==50
            assert summary['direction']=='insufficient'
            assert any(x['key']=='test_failed' for x in summary['improvements'])
            ab=api('ab?evaluation_id=doc-eval&left=A&right=B')
            assert ab['comparable'] and ab['left']['pass_rate']==0 and ab['right']['pass_rate']==100
            api('ab?evaluation_id=doc-eval&left=A&right=A',expected=400)
            changed_start=event('B','task.started',{**new['state'], 'title':'rewritten control'},'self_report')
            api('api/events','POST',{'events':[changed_start]},409,collector)
            # Rules/Skills changes require new verification even if the code candidate stays the same.
            update=event('B','candidate.snapshot',dict(candidate_id=candidate,complete=True,rules=[],skills=[dict(path='skills/doc/SKILL.md',sha256='b'*64)]))
            api('api/events','POST',{'events':[update]},who=collector)
            changed=api(f"runs/{new['id']}")['run']
            assert changed['exit_status']=='incomplete' and any('Skills' in reason for reason in changed['gate_reasons'])
            # New template versions do not rewrite already evaluated policies.
            api('templates','POST',{**policy,'version':1,'suite_version':'doc-v2'})
            assert api(f"runs/{new['id']}")['run']['policy']['suite_version']=='doc-v1'
            # Missing matching controls, unchanged declared versions or unverified results block claims.
            l, r=copy.deepcopy(old),copy.deepcopy(new)
            r['state']['model_version']='different'
            assert not ab_compare([l,r],'doc-eval','A','B')['comparable']
            r=copy.deepcopy(new);r['state']['skills_version']='skill-A'
            assert not ab_compare([l,r],'doc-eval','A','B')['comparable']
            r=copy.deepcopy(new);r['state']['candidate_id']='b'*64
            assert not ab_compare([l,r],'doc-eval','A','B')['comparable']
            # Older check arriving late contributes to first-pass/count statistics.
            s={};project(s,event('late','check.completed',dict(kind='test',exit_code=0)))
            late=event('late','check.completed',dict(kind='test',exit_code=1));late['local_sequence']=1
            project(s,late)
            assert s['checks']['test']['exit_code']==0 and s['attempt_stats']['test']['count']==2
            assert s['attempt_stats']['test']['first']['exit_code']==1
            # Ten effective samples per window permit an observation, never a causal claim.
            now=dt.datetime.now(dt.timezone.utc); samples=[]
            for index in range(10):
                for age,source in [(1,new),(8,old)]:
                    item=copy.deepcopy(source);item['id']=index+age*100
                    item['state']['started_at']=(now-dt.timedelta(days=age)).isoformat();samples.append(item)
            assert insights(samples,7,now=now)['direction']=='up'
            with app.connect() as conn:
                conn.execute("UPDATE module_permissions SET can_view=1,can_create=1,can_edit=1,can_delete=1 WHERE module_key='ai-audit' AND user_type_key='default'")
                home=conn.execute("SELECT org_unit_id FROM users WHERE username='admin'").fetchone()[0]
                other=next(unit['path'] for unit in app.organization_rows(conn) if unit['id']!=home)
            assert api('insights',who=user)['current']['runs']==0
            assert api('health',who=user)['clients']==[]
            assert api('experiments',who=user)['experiments']==[]
            assert api('ab?evaluation_id=doc-eval&left=A&right=B',who=user)['cases']==[]
            api('templates','POST',{**policy,'version':2},403,user)
            admin.addheaders=[('X-Team-Org-Path',other)]
            assert api('insights')['current']['runs']==0
            assert api('health')['clients']==[]
            assert api('experiments')['experiments']==[]
            assert api('templates')['templates'][1]['template_version']==0
            admin.addheaders=[]
            api(f"clients/{c['id']}",'DELETE')
            api('api/heartbeat','POST',{'pending':0},401,collector)
            print('AI audit v3: automatic document exits, immutable templates, trends, evidence suggestions, controlled repeated A/B, health, ACL/org isolation and revocation OK')
        finally:
            http.shutdown();http.server_close();thread.join(5)


if __name__=='__main__':main()
