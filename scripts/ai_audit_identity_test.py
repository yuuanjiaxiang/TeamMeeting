"""OS identity claims are scoped by explicit trusted networks, existing users and write-only devices."""
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.request import build_opener
from forum_smoke_test import start_server, login, request_json


def main():
    with tempfile.TemporaryDirectory(prefix='audit-identity-') as folder:
        os.environ.update(TEAM_LOOP_DATA_DIR=folder,TEAM_LOOP_DB_PATH=str(Path(folder)/'test.db'),TEAM_LOOP_BACKUP_DIR=str(Path(folder)/'backup'),TEAM_LOOP_ENV='gray',TEAM_LOOP_TRUST_PROXY='0')
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import server as app
        app.init_db();app.init_db()
        http,thread=start_server(app.Handler);base=f'http://127.0.0.1:{http.server_port}'
        admin,user=login(base,'admin','admin123'),login(base,'user','user123')
        anonymous=build_opener()
        def api(path,method='GET',body=None,status=200,who=None):return request_json(who or admin,base+'/api/ai-audit/'+path,method,body,status)
        with app.connect() as conn:
            conn.execute("UPDATE users SET employee_id='y00015916' WHERE username='user'")
            uid=str(conn.execute("SELECT id FROM users WHERE username='user'").fetchone()[0])
        payload={'username':'CORP\\Y00015916','device_id':'test-device','device_token':'a'*64,'label':'DSH test'}
        try:
            api('api/enroll','POST',payload,403,anonymous)
            api('enrollment-settings','POST',{'enabled':True,'networks':['0.0.0.0/0'],'version':''},400)
            api('enrollment-settings','POST',{'enabled':True,'networks':['127.0.0.1/32'],'version':''})
            api('api/enroll','POST',payload,403,anonymous)  # Module ACL still applies.
            with app.connect() as conn:conn.execute("UPDATE module_permissions SET can_view=1,can_create=1 WHERE module_key='ai-audit' AND user_type_key='default'")
            result=api('api/enroll','POST',payload,who=anonymous)
            assert result['member_id']==uid and result['os_username']=='y00015916'
            assert 'token' not in result
            assert api('api/enroll','POST',payload,who=anonymous)['id']==result['id']
            with app.connect() as conn:
                assert conn.execute('SELECT COUNT(*) FROM ai_audit_clients WHERE device_key=?',('test-device',)).fetchone()[0]==1
                assert conn.execute('SELECT token_hash FROM ai_audit_clients WHERE id=?',(result['id'],)).fetchone()[0]==hashlib.sha256(payload['device_token'].encode()).hexdigest()
            api('api/enroll','POST',{**payload,'device_token':'b'*64},403,anonymous)
            api('api/enroll','POST',{**payload,'username':'unknown'},403,anonymous)
            spoof=build_opener();spoof.addheaders=[('X-Forwarded-For','127.0.0.1')]
            api('api/enroll','POST',payload,403,spoof)
            api('enrollment-settings',status=403,who=user)
            collector=build_opener();collector.addheaders=[('Authorization','Bearer '+payload['device_token'])]
            api('api/heartbeat','POST',{'pending':0,'version':'0.3.1'},who=collector)
            event=dict(schema_version=1,event_id='os-e1',client_id='test-device',member_id=uid,task_id='OS-1',run_id='os-run',time='2026-12-03T00:00:00Z',local_sequence=1,type='task.started',evidence='self_report',data={'title':'OS-mapped task'})
            api('api/events','POST',{'events':[event]},who=collector)
            assert api('runs',who=user)['runs'][0]['user_id']==int(uid)
            api('runs',status=401,who=collector)  # No login/read authority is created.
            assert api('clients',who=user)['clients'][0]['os_username']=='y00015916'
            with app.connect() as conn:conn.execute("UPDATE users SET username='y00015916' WHERE username='admin'")
            api('api/enroll','POST',payload,403,anonymous)  # Ambiguous employee/login matches are refused.
            with app.connect() as conn:conn.execute("UPDATE users SET username='admin' WHERE username='y00015916'")
            settings=api('enrollment-settings')
            api('enrollment-settings','POST',{'enabled':True,'networks':['10.0.0.0/8'],'version':settings['version']})
            api('api/enroll','POST',payload,403,anonymous)
            settings=api('enrollment-settings')
            api('enrollment-settings','POST',{'enabled':True,'networks':['127.0.0.1/32'],'version':settings['version']})
            api(f"clients/{result['id']}",'DELETE',who=user,status=403)  # User does not have delete permission.
            with app.connect() as conn:conn.execute('UPDATE ai_audit_clients SET revoked_at=? WHERE id=?',('2026-12-03',result['id']))
            api('api/enroll','POST',payload,403,anonymous)
            api('api/heartbeat','POST',{'pending':0},401,collector)
            print('OS enrollment: employee ID mapping, ACLs, trusted source, normalized identity, idempotent device proof, ambiguity, revocation and write-only isolation OK')
        finally:http.shutdown();http.server_close();thread.join(5)


if __name__=='__main__':main()
