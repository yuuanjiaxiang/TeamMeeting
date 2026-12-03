import {collectorFixture,waitIdentity} from './collector-fixture.mjs';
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
  const endpoint=await collectorFixture(t);
  const config=options({endpoint,cacheDir:join(dir,'cache'),workspaceRoot:repo,autoBind:true,taskType:'document'});
  const handlers=new Map(),tools=new Map(),cleanup=[];
  apply({tools:{register(t){tools.set(t.name,t);}},on(k,v){handlers.set(k,v);},effect(fn){cleanup.push(fn());}},config);
  t.after(()=>cleanup.forEach(fn=>fn()));
  const session={id:'auto-doc',header:{cwd:repo}};await waitIdentity(tools,session);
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
test('import accepts employee config only, requires no manual credential and rejects old config',async t=>{
  const dir=temporary(t),endpoint=await collectorFixture(t),file=join(dir,'export.json'),dest=join(dir,'private','connection-v2.json');
  const oldCache=process.env.DSH_AUDIT_CACHE;
  try {
    process.env.DSH_AUDIT_CACHE=join(dir,'cache');
    writeFileSync(file,JSON.stringify({schema_version:2,identityMode:'os-user',endpoint,taskType:'document'}));
    assert.equal((await configure(file,dir,dest)).connected,true);
    const config=options({connectionFile:dest});
    assert.equal(config.autoBind,true);assert.equal(config.taskType,'document');assert.equal(config.memberId,'42');
    assert.equal(JSON.parse(readFileSync(dest,'utf8')).token,undefined);
    if(process.platform!=='win32')assert.equal(statSync(dest).mode&0o777,0o600);
    writeFileSync(file,JSON.stringify({schema_version:1,endpoint,token:'legacy',memberId:'42'}));
    await assert.rejects(configure(file,dir,dest));
    assert.equal(options({connectionFile:dest}).memberId,'42');
  } finally {if(oldCache===undefined)delete process.env.DSH_AUDIT_CACHE;else process.env.DSH_AUDIT_CACHE=oldCache;}
});
test('Skills entry hashes update after edits, without copying contents into telemetry',t=>{
  const root=temporary(t),path=join(root,'skills','repair');mkdirSync(path,{recursive:true});
  writeFileSync(join(path,'SKILL.md'),'first private content');
  const first=skillVersions(root);assert.equal(first.length,1);
  writeFileSync(join(path,'SKILL.md'),'second private content');
  assert.notEqual(skillVersions(root)[0].sha256,first[0].sha256);
  assert.ok(!JSON.stringify(first).includes('private content'));
});
