import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync,mkdirSync,writeFileSync,readdirSync,readFileSync,rmSync,statSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { execFileSync } from 'node:child_process';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { Store,options,skillVersions } from '../src/core.mjs';
import { apply } from '../src/index.mjs';
import { configure } from '../bin/configure.mjs';
function temporary(t){const dir=mkdtempSync(join(tmpdir(),'audit-onboard-'));t.after(()=>rmSync(dir,{recursive:true,force:true}));return dir;}
test('automatic binding is limited to the opted-in workspace and does not capture prompt contents',async t=>{
  const dir=temporary(t),repo=join(dir,'repo'),outside=join(dir,'outside');mkdirSync(repo);mkdirSync(outside);
  execFileSync('git',['init','-q',repo]);execFileSync('git',['-C',repo,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','--allow-empty','-qm','initial']);
  const config=options({cacheDir:join(dir,'cache'),workspaceRoot:repo,autoBind:true,taskType:'document'});
  const handlers=new Map(),tools=new Map(),cleanup=[];
  apply({tools:{register(t){tools.set(t.name,t);}},on(k,v){handlers.set(k,v);},effect(fn){cleanup.push(fn());}},config);
  t.after(()=>cleanup.forEach(fn=>fn()));
  const session={id:'auto-doc',header:{cwd:repo}};
  handlers.get('session/event')(session,{type:'assistant/message',seq:1,data:{turn:1,step:1,message:{text:'SECRET-PROMPT'}}});
  const store=new Store(config),b=store.get(session.id);assert.equal(b.task_type,'document');
  handlers.get('tools/result')({agent:{session},name:'edit',callId:'1'},{isError:false});
  assert.equal(store.get(session.id).run_id,b.run_id);
  handlers.get('tools/result')({agent:{session:{id:'outside',header:{cwd:outside}}},name:'edit'},{isError:false});
  assert.equal(store.get('outside'),null);
  handlers.get('session/event')({id:'no-workspace'},{type:'assistant/message',data:{}});
  assert.equal(store.get('no-workspace'),null);
  const events=readdirSync(store.pending).map(p=>JSON.parse(readFileSync(join(store.pending,p),'utf8')));
  assert.equal(events.filter(e=>e.type==='task.started').length,1);
  assert.ok(!JSON.stringify(events).includes('SECRET-PROMPT'));
  assert.equal((await tools.get('audit_status').execute({}, {agent:{session}})).bound,true);
});
test('one-file import saves isolated connection config and checks server membership without environment variables',async t=>{
  const dir=temporary(t);const server=createServer(async(req,res)=>{
    assert.equal(req.url,'/api/ai-audit/api/heartbeat');assert.equal(req.headers.authorization,'Bearer test-import-token');
    for await(const _ of req){}res.setHeader('Content-Type','application/json');res.end(JSON.stringify({ok:true,member_id:'42'}));
  });server.listen(0,'127.0.0.1');await once(server,'listening');t.after(()=>new Promise(r=>server.close(r)));
  const file=join(dir,'export.json'),dest=join(dir,'private','connection.json');
  writeFileSync(file,JSON.stringify({schema_version:1,endpoint:'http://127.0.0.1:'+server.address().port+'/api/ai-audit',token:'test-import-token',memberId:'42',taskType:'document'}));
  const result=await configure(file,dir,dest);assert.equal(result.connected,true);
  const config=options({connectionFile:dest,cacheDir:join(dir,'cache')});
  assert.equal(config.autoBind,true);assert.equal(config.taskType,'document');assert.equal(config.memberId,'42');assert.equal(config.token,'test-import-token');
  if(process.platform!=='win32')assert.equal(statSync(dest).mode&0o777,0o600);
  const oldCache=process.env.DSH_AUDIT_CACHE;
  try {
    process.env.DSH_AUDIT_CACHE=join(dir,'cache');mkdirSync(join(dir,'cache','pending'),{recursive:true});
    writeFileSync(join(dir,'cache','pending','event.json'),'{}');
    const changed=JSON.parse(readFileSync(file,'utf8'));changed.token='new-credential';writeFileSync(file,JSON.stringify(changed));
    await assert.rejects(configure(file,dir,dest),/original credential/);
    assert.equal(options({connectionFile:dest}).token,'test-import-token');
  } finally {if(oldCache===undefined)delete process.env.DSH_AUDIT_CACHE;else process.env.DSH_AUDIT_CACHE=oldCache;}
  writeFileSync(file,JSON.stringify({schema_version:1,endpoint:'https://example.invalid/?token=secret',token:'t',memberId:'42'}));
  await assert.rejects(configure(file,dir,dest));assert.equal(options({connectionFile:dest}).token,'test-import-token');
});
test('Skills entry hashes update after edits, without copying contents into telemetry',t=>{
  const root=temporary(t),path=join(root,'skills','repair');mkdirSync(path,{recursive:true});
  writeFileSync(join(path,'SKILL.md'),'first private content');
  const first=skillVersions(root);assert.equal(first.length,1);
  writeFileSync(join(path,'SKILL.md'),'second private content');
  assert.notEqual(skillVersions(root)[0].sha256,first[0].sha256);
  assert.ok(!JSON.stringify(first).includes('private content'));
});
