"""Verify the new Python transport rejects redirects and scopes TLS opt-out to its opener."""
import importlib.util
import json
import os
from pathlib import Path
import ssl
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler
from urllib.error import HTTPError, URLError
from forum_smoke_test import start_server

ROOT = Path(__file__).resolve().parents[1]


def main():
    spec=importlib.util.spec_from_file_location('cpd_transport',ROOT/'plugins/cpd-team-audit/reporter.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    os.environ['USERNAME']='test-employee'
    class Endpoint(BaseHTTPRequestHandler):
        redirect=False
        seen=[]
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            self.seen.append((self.path,self.headers.get('X-Team-Audit-Protocol'),body))
            if self.redirect:
                self.send_response(301);self.send_header('Location','https://example.invalid/should-not-follow');self.end_headers()
            else:
                data=json.dumps({'ok':True,'employee_id':body.get('employee_id'),'member_id':'42'}).encode()
                self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        def log_message(self,*args):pass
    with tempfile.TemporaryDirectory(prefix='cpd-transport-') as directory:
        root=Path(directory);platform=root/'platform';platform.mkdir()
        http,thread=start_server(Endpoint)
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        key,cert=root/'key.pem',root/'cert.pem'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                        '-subj','/CN=localhost','-keyout',str(key),'-out',str(cert)],
                       check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        context.load_cert_chain(str(cert),str(key))
        http.socket=context.wrap_socket(http.socket,server_side=True)
        config={'platform_root':str(platform),'endpoint':'https://127.0.0.1:'+str(http.server_port)+'/api/ai-audit'}
        default_factory=ssl._create_default_https_context
        sender=module.Reporter(config,root/'strict')
        try:
            try:sender.enroll();raise AssertionError('Self-signed certificate accepted by default')
            except URLError:pass
            sender.db.close()
            sender=module.Reporter(dict(config,tlsRejectUnauthorized=False),root/'explicit')
            sender.enroll();assert sender.member=='42'
            assert Endpoint.seen[-1][1]=='2'
            Endpoint.redirect=True
            try:sender.enroll();raise AssertionError('Redirect followed')
            except HTTPError as error:assert error.code==301
            assert ssl._create_default_https_context is default_factory
            print('CPD transport PASS: default TLS refusal, collector-scoped opt-out, protocol header and redirect refusal')
        finally:
            sender.db.close();http.shutdown();http.server_close();thread.join(5)


if __name__=='__main__':main()
