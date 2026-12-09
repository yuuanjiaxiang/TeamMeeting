"""Employee-only registration, source IP recording and protocol isolation on a temporary DB."""
import hashlib
import os
import sys
import tempfile
from pathlib import Path
from urllib.request import build_opener
from forum_smoke_test import start_server, login, request_json


def main():
    with tempfile.TemporaryDirectory(prefix='audit-identity-') as folder:
        os.environ.update(TEAM_LOOP_DATA_DIR=folder, TEAM_LOOP_DB_PATH=str(Path(folder)/'test.db'), TEAM_LOOP_BACKUP_DIR=str(Path(folder)/'backup'), TEAM_LOOP_ENV='gray', TEAM_LOOP_TRUST_PROXY='1' if '--trusted-proxy' in sys.argv else '0')
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import server as app
        app.init_db(); app.init_db()
        http,thread=start_server(app.Handler); base=f'http://127.0.0.1:{http.server_port}'
        admin,user=login(base,'admin','admin123'),login(base,'user','user123')
        anonymous=build_opener(); anonymous.addheaders=[('X-Team-Audit-Protocol','2')]
        def api(path,method='GET',body=None,status=200,who=None):
            return request_json(who or admin,base+'/api/ai-audit/'+path,method,body,status)
        with app.connect() as conn:
            conn.execute("UPDATE users SET employee_id='y00015916' WHERE username='user'")
            uid=str(conn.execute("SELECT id FROM users WHERE username='user'").fetchone()[0])
        payload={'employee_id':'CORP\\Y00015916','device_id':'test-device','device_token':'a'*64,'label':'DSH test'}
        try:
            api('api/enroll','POST',payload,426,build_opener())
            api('enrollment-settings',status=404)
            api('clients','POST',{'label':'legacy'},404)
            # No subnet settings, module write permission or personal approval required.
            result=api('api/enroll','POST',payload,who=anonymous)
            assert result['member_id']==uid and result['employee_id']=='y00015916'
            assert result['source_ip']=='127.0.0.1' and result['ip_source']=='peer'
            assert 'token' not in result
            assert api('api/enroll','POST',payload,who=anonymous)['id']==result['id']
            with app.connect() as conn:
                assert conn.execute('SELECT token_hash FROM ai_audit_clients WHERE id=?',(result['id'],)).fetchone()[0]==hashlib.sha256(payload['device_token'].encode()).hexdigest()
            api('api/enroll','POST',{**payload,'device_token':'b'*64},403,anonymous)
            api('api/enroll','POST',{**payload,'employee_id':'user'},403,anonymous) # Login name is not a fallback.
            spoof=build_opener(); spoof.addheaders=[('X-Team-Audit-Protocol','2'),('X-Forwarded-For','10.99.88.77')]
            observed=api('api/enroll','POST',payload,who=spoof)
            assert observed['source_ip']==('10.99.88.77' if '--trusted-proxy' in sys.argv else '127.0.0.1')
            assert observed['ip_source']==('trusted_proxy' if '--trusted-proxy' in sys.argv else 'peer')
            collector=build_opener(); collector.addheaders=[('X-Team-Audit-Protocol','2'),('Authorization','Bearer '+payload['device_token'])]
            api('api/heartbeat','POST',{'pending':0,'version':'0.4.0'},who=collector)
            event=dict(schema_version=1,event_id='os-e1',client_id='test-device',member_id=uid,task_id='OS-1',run_id='os-run',time='2026-12-03T00:00:00Z',local_sequence=1,type='task.started',evidence='self_report',data={'title':'OS-mapped task'})
            api('api/events','POST',{'events':[event]},who=collector)
            api('runs',status=401,who=collector)
            api('runs',status=403,who=user) # Collection does not grant dashboard access.
            detail=api(f"runs/{api('runs')['runs'][0]['id']}")
            assert detail['events'][0]['source_ip']=='127.0.0.1'
            assert api('health')['clients'][0]['last_ip']=='127.0.0.1'
            with app.connect() as conn:
                conn.execute("UPDATE users SET username='y00015916' WHERE username='admin'")
            assert api('api/enroll','POST',payload,who=anonymous)['member_id']==uid # Username collision irrelevant.
            with app.connect() as conn:
                conn.execute("UPDATE users SET active=0 WHERE username='user'")
            api('api/enroll','POST',payload,403,anonymous)
            with app.connect() as conn:
                conn.execute("UPDATE users SET active=1 WHERE username='user'")
                conn.execute('UPDATE ai_audit_clients SET protocol_version=1 WHERE id=?',(result['id'],))
            api('api/heartbeat','POST',{'pending':0},401,collector)
            with app.connect() as conn:
                conn.execute('UPDATE ai_audit_clients SET protocol_version=2,revoked_at=? WHERE id=?',('2026-12-03',result['id']))
            api('api/enroll','POST',payload,403,anonymous)
            api('api/heartbeat','POST',{'pending':0},401,collector)
            print('Employee-only enrollment, no network admission, IP provenance, legacy rejection, revoked device and read isolation OK')
        finally:
            http.shutdown(); http.server_close(); thread.join(5)


if __name__=='__main__':main()
