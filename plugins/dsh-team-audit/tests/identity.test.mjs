import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync,rmSync,writeFileSync,mkdirSync,readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { options,Store } from '../src/core.mjs';
import { enroll } from '../src/identity.mjs';
import { osUsername } from '../src/connection.mjs';

function fixture(t){const dir=mkdtempSync(join(tmpdir(),'audit-os-'));t.after(()=>rmSync(dir,{recursive:true,force:true}));return dir;}
test('reads only the OS login name, including Windows domain normalization',()=>{
  const old=process.env.USERNAME;
  try{process.env.USERNAME='CORP\\Y00015916';assert.equal(osUsername(),'y00015916');}
  finally{if(old===undefined)delete process.env.USERNAME;else process.env.USERNAME=old;}
});
test('OS registration persists a write credential, reuses proof, and does not submit a bearer during enrollment',async t=>{
  const dir=fixture(t),requests=[];
  const server=createServer(async(req,res)=>{
    assert.equal(req.url,'/api/ai-audit/api/enroll');assert.equal(req.headers.authorization,undefined);
    const chunks=[];for await(const c of req)chunks.push(c);const value=JSON.parse(Buffer.concat(chunks));requests.push(value);
    res.setHeader('Content-Type','application/json');res.end(JSON.stringify({ok:true,member_id:'42',employee_id:'y00015916',expires_at:'2027-01-01T00:00:00'}));
  });server.listen(0,'127.0.0.1');await once(server,'listening');t.after(()=>new Promise(r=>server.close(r)));
  const config=options({cacheDir:dir,workspaceRoot:dir});config.endpoint='http://127.0.0.1:'+server.address().port+'/api/ai-audit';config.identityMode='os-user';config.osUsername='y00015916';config.token='';
  await enroll(config);assert.equal(config.memberId,'42');assert.match(config.token,/^[a-f0-9]{64}$/);
  await enroll(config);assert.equal(requests[0].device_token,requests[1].device_token);
  assert.equal(JSON.parse(readFileSync(join(dir,'auto-device.json'),'utf8')).memberId,'42');
  new Store(config);writeFileSync(join(dir,'pending','bad.json'),JSON.stringify({member_id:'99'}));
  await assert.rejects(enroll(config),e=>e.code==='AUDIT_IDENTITY_PENDING');
  assert.equal(JSON.parse(readFileSync(join(dir,'pending','bad.json'),'utf8')).member_id,'99');
});
test('shared team connection requires no token/member ID and preserves the selected workspace',t=>{
  const dir=fixture(t),file=join(dir,'team.json');
  writeFileSync(file,JSON.stringify({schema_version:2,endpoint:'https://example.invalid/api/ai-audit',identityMode:'os-user',autoBind:true,workspaceRoot:dir}));
  const config=options({connectionFile:file,cacheDir:join(dir,'cache')});
  assert.equal(config.identityMode,'os-user');assert.equal(config.memberId,'unassigned');assert.equal(config.token,'');assert.equal(config.autoBind,true);
});
test('first active session is bound after asynchronous OS registration without unassigned events',async t=>{
  const dir=fixture(t),events=[];
  const server=createServer(async(req,res)=>{
    const chunks=[];for await(const c of req)chunks.push(c);const body=JSON.parse(Buffer.concat(chunks));
    res.setHeader('Content-Type','application/json');
    if(req.url.endsWith('/enroll'))res.end(JSON.stringify({ok:true,employee_id:body.employee_id,member_id:'42'}));
    else if(req.url.endsWith('/events')){events.push(...body.events);res.end(JSON.stringify({accepted_ids:body.events.map(e=>e.event_id)}));}
    else res.end(JSON.stringify({ok:true,member_id:'42'}));
  });server.listen(0,'127.0.0.1');await once(server,'listening');t.after(()=>new Promise(r=>server.close(r)));
  const { apply }=await import('../src/index.mjs');
  const handlers=new Map(),tools=new Map(),cleanup=[];
  apply({tools:{register(d){tools.set(d.name,d);}},on(k,h){handlers.set(k,h);},effect(fn){cleanup.push(fn());}},
    {cacheDir:dir,workspaceRoot:dir,identityMode:'os-user',autoBind:true,endpoint:'http://127.0.0.1:'+server.address().port+'/api/ai-audit'});
  t.after(()=>cleanup.forEach(fn=>fn()));
  const session={id:'first-session',header:{cwd:dir}};
  handlers.get('session/event')(session,{type:'assistant/message',data:{message:{text:'not collected'}}});
  for(let i=0;i<100&&!events.length;i++)await new Promise(r=>setTimeout(r,10));
  assert.ok(events.length);assert.ok(events.every(e=>e.member_id==='42'));
  const status=await tools.get('audit_status').execute({}, {agent:{session}});
  assert.equal(status.identityReady,true);assert.equal(status.bound,true);assert.equal(status.memberId,'42');
  assert.equal(status.token,undefined);
});
