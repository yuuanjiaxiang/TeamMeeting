import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:https';
import { once } from 'node:events';
import { mkdtempSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { Store, options, uploadErrorSummary } from '../src/core.mjs';

async function fixture(t,handler) {
  const dir=mkdtempSync(join(tmpdir(),'audit-tls-'));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  // Generate a fresh test identity outside the repository; never ship private key fixtures.
  const key=join(dir,'key.pem'),cert=join(dir,'cert.pem');
  execFileSync('openssl',['req','-x509','-newkey','rsa:2048','-nodes','-days','1',
    '-subj','/CN=localhost','-keyout',key,'-out',cert],{stdio:'ignore'});
  const server=createServer({key:readFileSync(key),cert:readFileSync(cert)},handler);
  server.listen(0,'127.0.0.1');await once(server,'listening');
  t.after(()=>new Promise(resolve=>server.close(resolve)));
  const config=options({cacheDir:dir,workspaceRoot:dir,memberId:'test',tlsRejectUnauthorized:true,
    endpoint:'https://127.0.0.1:'+server.address().port+'/api/ai-audit'});
  const store=new Store(config);store.bind('s',{task_id:'TLS-TEST',title:'TLS upload'});
  return {config,store};
}
test('self-signed TLS fails by default; collector-only opt-out uploads and acknowledges cached events',async t=>{
  let received=0;
  const {config,store}=await fixture(t,async(req,res)=>{
    received++;
    assert.equal(req.url,'/api/ai-audit/api/events');
    assert.equal(req.headers.authorization,'Bearer test-only-token');
    const chunks=[];for await(const chunk of req)chunks.push(chunk);
    const events=JSON.parse(Buffer.concat(chunks)).events;
    res.writeHead(200,{'Content-Type':'application/json'});
    res.end(JSON.stringify({accepted_ids:events.map(e=>e.event_id)}));
  });
  config.token='test-only-token';
  // Windows TLS inspection can present an untrusted chain instead of the leaf.
  await assert.rejects(store.flush(),error=>['DEPTH_ZERO_SELF_SIGNED_CERT','UNABLE_TO_VERIFY_LEAF_SIGNATURE','SELF_SIGNED_CERT_IN_CHAIN'].includes(error.cause?.code));
  assert.equal(received,0);assert.equal(readdirSync(store.pending).length,1);
  const originalEnv=process.env.NODE_TLS_REJECT_UNAUTHORIZED;
  config.tlsRejectUnauthorized=false;
  assert.equal((await store.flush()).sent,1);
  assert.equal(received,1);assert.equal(readdirSync(store.pending).length,0);
  assert.equal(process.env.NODE_TLS_REJECT_UNAUTHORIZED,originalEnv);
  config.tlsRejectUnauthorized=true;store.bind('s2',{task_id:'TLS-AGAIN',title:'Verify default restored'});
  await assert.rejects(store.flush());assert.equal(received,1);
});
test('TLS opt-out still rejects redirects and preserves pending events',async t=>{
  let requests=0;
  const {config,store}=await fixture(t,(req,res)=>{
    requests++;res.writeHead(301,{Location:'/other'});res.end();
  });
  config.tlsRejectUnauthorized=false;
  await assert.rejects(store.flush(),/Collector HTTP 301/);
  assert.equal(requests,1);assert.equal(readdirSync(store.pending).length,1);
});
test('TLS opt-out preserves events without accepted_ids or on HTTP refusal',async t=>{
  let status=401;
  const {config,store}=await fixture(t,(req,res)=>{res.writeHead(status);res.end('{}');});
  config.tlsRejectUnauthorized=false;
  await assert.rejects(store.flush(),/Collector HTTP 401/);
  status=200;await assert.rejects(store.flush(),/Invalid acknowledgement/);
  assert.equal(readdirSync(store.pending).length,1);
});
test('TLS configuration accepts only boolean configuration and ignores old environment opt-out',()=>{
  const old=process.env.DSH_AUDIT_TLS_REJECT_UNAUTHORIZED;
  const dir=mkdtempSync(join(tmpdir(),'audit-tls-config-'));
  const base={cacheDir:dir,workspaceRoot:dir};
  try{
    delete process.env.DSH_AUDIT_TLS_REJECT_UNAUTHORIZED;
    assert.equal(options(base).tlsRejectUnauthorized,true);
    process.env.DSH_AUDIT_TLS_REJECT_UNAUTHORIZED='0';
    assert.equal(options(base).tlsRejectUnauthorized,true);
    assert.equal(options({...base,tlsRejectUnauthorized:false}).tlsRejectUnauthorized,false);
    assert.equal(options({...base,tlsRejectUnauthorized:true}).tlsRejectUnauthorized,true);
    assert.throws(()=>options({...base,tlsRejectUnauthorized:'false'}),/must be boolean/);
  }finally{
    if(old===undefined)delete process.env.DSH_AUDIT_TLS_REJECT_UNAUTHORIZED;
    else process.env.DSH_AUDIT_TLS_REJECT_UNAUTHORIZED=old;
    rmSync(dir,{recursive:true,force:true});
  }
});
test('upload diagnostics do not expose URLs, tokens or event content',()=>{
  assert.equal(uploadErrorSummary(new Error('Collector HTTP 403')),'Collector HTTP 403');
  assert.equal(uploadErrorSummary({cause:{code:'DEPTH_ZERO_SELF_SIGNED_CERT'}}),'DEPTH_ZERO_SELF_SIGNED_CERT');
  assert.ok(!uploadErrorSummary(new Error('https://private/?token=SECRET')).includes('SECRET'));
});
