import {collectorFixture,waitIdentity} from './collector-fixture.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { execFileSync, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { Store, options, snapshot } from '../src/core.mjs';
import { apply, Config } from '../src/index.mjs';
import { testSummary } from '../bin/audit-run.mjs';
function fixture(t){const dir=mkdtempSync(join(tmpdir(),'dsh-audit-test-'));t.after(()=>rmSync(dir,{recursive:true,force:true}));const config=options({cacheDir:join(dir,'cache'),workspaceRoot:dir,});return {dir,config,store:new Store(config)};}
const pending=store=>readdirSync(store.pending).filter(n=>n.endsWith('.json')).map(n=>JSON.parse(readFileSync(join(store.pending,n),'utf8')));
test('binding resumes run, event data durable, retries preserve event identity',t=>{const {store}=fixture(t);const a=store.bind('s',{task_id:'T1',title:'EH'}),b=store.bind('s',{task_id:'T1',title:'EH'});assert.equal(a.run_id,b.run_id);assert.equal(pending(store).length,1);assert.equal(store.get('s').run_id,a.run_id);assert.notEqual(store.bind('other',{task_id:'T2',title:'Second'}).run_id,a.run_id);});
test('session scoped attribution, sanitize sensitive content, listener cleanup',async t=>{
  const {config,store}=fixture(t);config.endpoint=await collectorFixture(t);const handlers=new Map(),tools=new Map(),dispose=[];
  apply({tools:{register(x){tools.set(x.name,x);}},on(n,h){handlers.set(n,h);},effect(fn){dispose.push(fn());}},config);
  const exec={agent:{session:{id:'s'}},callId:'call-1',name:'shell'};
  await waitIdentity(tools,exec.agent.session);
  await tools.get('audit_task_start').execute({task_id:'T1',title:'EH'},exec);
  handlers.get('tools/result')({...exec,arguments:{password:'DO-NOT-STORE'}},{isError:false,content:[{text:'SECRET-OUTPUT'}]});
  handlers.get('tools/result')({...exec,agent:{session:{id:'unbound'}}},{isError:false});
  handlers.get('session/event')({id:'s'},{type:'assistant/message',seq:4,data:{turn:1,step:1,message:{text:'PRIVATE'},usage:{inputTokens:12,outputTokens:3}}});
  const es=pending(store),serialized=JSON.stringify(es);assert.equal(es.length,3);assert.ok(!serialized.includes('DO-NOT-STORE'));assert.ok(!serialized.includes('SECRET-OUTPUT'));assert.ok(!serialized.includes('PRIVATE'));assert.equal(es.find(e=>e.type==='request.completed').data.inputTokens,12);dispose.forEach(f=>f());
});
test('Standard Schema rejects invalid configuration',()=>{assert.ok(Config['~standard'].validate({flushIntervalMs:-1}).issues);});
test('snapshot includes untracked code and changes invalidate candidate',t=>{const {dir}=fixture(t);const git=(...args)=>execFileSync('git',['-C',dir,...args]);git('init','-q');git('config','user.email','test@example.invalid');git('config','user.name','Test');writeFileSync(join(dir,'a.js'),'one');git('add','a.js');git('commit','-qm','base');const a=snapshot(dir);assert.ok(a.complete);writeFileSync(join(dir,'b.js'),'two');assert.notEqual(snapshot(dir).candidate_id,a.candidate_id);writeFileSync(join(dir,'a.js'),'changed');assert.notEqual(snapshot(dir).candidate_id,a.candidate_id);});
test('structured test report rejects empty and incomplete suites',()=>{assert.throws(()=>testSummary({suite_version:'v1',passed:0,failed:0,not_run:0,skipped:0}));assert.throws(()=>testSummary({suite_version:'v1',passed:'12'}));assert.equal(testSummary({suite_version:'v1',passed:12,failed:0,not_run:0,skipped:0}).passed,12);});
test('wrapper runs a real command and records report against unchanged code',t=>{
  const {dir,config,store}=fixture(t),repo=join(dir,'repo');execFileSync('git',['init','-q',repo]);const git=(...a)=>execFileSync('git',['-C',repo,...a]);git('config','user.email','test@example.invalid');git('config','user.name','Test');writeFileSync(join(repo,'a.js'),'export const x=1;');git('add','.');git('commit','-qm','base');config.memberId='42';store.bind('s',{task_id:'T',title:'EH'});
  const report=join(dir,'report.json'),script='require("fs").writeFileSync(process.argv[1],JSON.stringify({suite_version:"v1",passed:2,failed:0,not_run:0,skipped:0}))';
  const command=[resolve('bin/audit-run.mjs'),'--session','s','--kind','test','--report',report,'--',process.execPath,'-e',script,report];
  const connection=join(dir,'connection.json');writeFileSync(connection,JSON.stringify({schema_version:2,identityMode:'os-user',endpoint:'http://127.0.0.1:1',workspaceRoot:repo}));
  writeFileSync(join(config.cacheDir,'auto-device.json'),JSON.stringify({protocol_version:2,username:config.osUsername,endpoint:'http://127.0.0.1:1',device_id:config.clientId,token:'c'.repeat(64),memberId:'42'}));
  command.splice(1,0,'--connection',connection);
  const env={...process.env,DSH_AUDIT_CACHE:config.cacheDir};
  const first=spawnSync(process.execPath,command,{env,encoding:'utf8'});assert.equal(first.status,0,first.stderr);assert.equal(pending(store).find(e=>e.type==='check.completed').data.result,'passed');
  const stale=spawnSync(process.execPath,command,{env,encoding:'utf8'});assert.equal(stale.status,2,stale.stderr);
});
