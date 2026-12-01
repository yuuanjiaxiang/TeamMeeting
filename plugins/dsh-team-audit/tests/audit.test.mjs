import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { execFileSync, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { Store, options, snapshot } from '../src/core.mjs';
import { apply, Config } from '../src/index.mjs';
import { createCollector } from '../server/server.mjs';
import { summarize } from '../server/model.mjs';
import { testSummary } from '../bin/audit-run.mjs';
function fixture(t){const dir=mkdtempSync(join(tmpdir(),'dsh-audit-test-'));t.after(()=>rmSync(dir,{recursive:true,force:true}));const config=options({cacheDir:join(dir,'cache'),workspaceRoot:dir,memberId:'member-test',clientId:'client-test'});return {dir,config,store:new Store(config)};}
const pending=store=>readdirSync(store.pending).filter(n=>n.endsWith('.json')).map(n=>JSON.parse(readFileSync(join(store.pending,n),'utf8')));
test('binding resumes run, event data durable, retries preserve event identity',t=>{const {store}=fixture(t);const a=store.bind('s',{task_id:'T1',title:'EH'}),b=store.bind('s',{task_id:'T1',title:'EH'});assert.equal(a.run_id,b.run_id);assert.equal(pending(store).length,1);assert.equal(store.get('s').run_id,a.run_id);assert.notEqual(store.bind('other',{task_id:'T2',title:'Second'}).run_id,a.run_id);});
test('session scoped attribution, sanitize sensitive content, listener cleanup',t=>{
  const {config,store}=fixture(t),handlers=new Map(),tools=new Map(),dispose=[];
  apply({tools:{register(x){tools.set(x.name,x);}},on(n,h){handlers.set(n,h);},effect(fn){dispose.push(fn());}},config);
  const exec={agent:{session:{id:'s'}},callId:'call-1',name:'shell'};
  tools.get('audit_task_start').execute({task_id:'T1',title:'EH'},exec);
  handlers.get('tools/result')({...exec,arguments:{password:'DO-NOT-STORE'}},{isError:false,content:[{text:'SECRET-OUTPUT'}]});
  handlers.get('tools/result')({...exec,agent:{session:{id:'unbound'}}},{isError:false});
  handlers.get('session/event')({id:'s'},{type:'assistant/message',seq:4,data:{turn:1,step:1,message:{text:'PRIVATE'},usage:{inputTokens:12,outputTokens:3}}});
  const es=pending(store),serialized=JSON.stringify(es);assert.equal(es.length,3);assert.ok(!serialized.includes('DO-NOT-STORE'));assert.ok(!serialized.includes('SECRET-OUTPUT'));assert.ok(!serialized.includes('PRIVATE'));assert.equal(es.find(e=>e.type==='request.completed').data.inputTokens,12);dispose.forEach(f=>f());
});
test('Standard Schema rejects invalid configuration',()=>{assert.ok(Config['~standard'].validate({flushIntervalMs:-1}).issues);});
test('offline events arriving out of order use local sequence',t=>{const {store}=fixture(t),b=store.bind('s',{task_id:'T',title:'EH'});store.emit(b,'candidate.snapshot',{candidate_id:'A',complete:true});store.emit(b,'candidate.snapshot',{candidate_id:'B',complete:true});const es=pending(store).sort((a,b)=>b.local_sequence-a.local_sequence);assert.equal(summarize(es)[0].candidate_id,'B');});
test('snapshot includes untracked code and changes invalidate candidate',t=>{const {dir}=fixture(t);const git=(...args)=>execFileSync('git',['-C',dir,...args]);git('init','-q');git('config','user.email','test@example.invalid');git('config','user.name','Test');writeFileSync(join(dir,'a.js'),'one');git('add','a.js');git('commit','-qm','base');const a=snapshot(dir);assert.ok(a.complete);writeFileSync(join(dir,'b.js'),'two');assert.notEqual(snapshot(dir).candidate_id,a.candidate_id);writeFileSync(join(dir,'a.js'),'changed');assert.notEqual(snapshot(dir).candidate_id,a.candidate_id);});
test('structured test report rejects empty and incomplete suites',()=>{assert.throws(()=>testSummary({suite_version:'v1',passed:0,failed:0,not_run:0,skipped:0}));assert.throws(()=>testSummary({suite_version:'v1',passed:'12'}));assert.equal(testSummary({suite_version:'v1',passed:12,failed:0,not_run:0,skipped:0}).passed,12);});
test('latest candidate and failed rerun prevent old pass reuse',t=>{
  const {store}=fixture(t),b=store.bind('s',{task_id:'T',title:'EH'});const es=pending(store);
  es.push(store.emit(b,'candidate.snapshot',{candidate_id:'A',complete:true}));
  es.push(store.emit(b,'check.completed',{kind:'test',candidate_id:'A',unchanged:true,result:'passed'},'tool'));
  es.push(store.emit(b,'review.recorded',{candidate_id:'A',outcome:'accepted',reviewer:'human'},'human'));
  es.push(store.emit(b,'candidate.snapshot',{candidate_id:'B',complete:true}));const r=summarize(es)[0];assert.equal(r.status,'stale');assert.equal(r.test,undefined);
});
test('new failed test invalidates earlier acceptance even for same code',t=>{
  const {store}=fixture(t),b=store.bind('s',{task_id:'T',title:'EH'}),es=pending(store);
  es.push(store.emit(b,'candidate.snapshot',{candidate_id:'A',complete:true}));
  es.push(store.emit(b,'check.completed',{kind:'test',candidate_id:'A',unchanged:true,result:'passed'},'tool'));
  es.push(store.emit(b,'review.recorded',{candidate_id:'A',outcome:'accepted',reviewer:'human'},'human'));
  es.push(store.emit(b,'check.completed',{kind:'test',candidate_id:'A',unchanged:true,result:'not_passed'},'tool'));
  assert.equal(summarize(es)[0].status,'stale');assert.equal(summarize(es)[0].test.result,'not_passed');
});
test('collector authenticates, deduplicates, and keeps unsent data offline',async t=>{
  const {config,store}=fixture(t);const server=createCollector({token:'test-token'});server.listen(0,'127.0.0.1');await once(server,'listening');t.after(()=>new Promise(r=>server.close(r)));
  config.endpoint='http://127.0.0.1:'+server.address().port;config.token='wrong';store.bind('s',{task_id:'T',title:'EH'});await assert.rejects(store.flush());assert.equal(pending(store).length,1);config.token='test-token';const e=pending(store)[0];assert.equal((await store.flush()).sent,1);assert.equal(pending(store).length,0);
  const h={Authorization:'Bearer test-token','Content-Type':'application/json'};
  const post=events=>fetch(config.endpoint+'/api/events',{method:'POST',headers:h,body:JSON.stringify({events})});assert.equal((await post([e])).status,200);
  const r=await fetch(config.endpoint+'/api/runs',{headers:h});assert.equal((await r.json()).runs[0].events.length,1);
  assert.equal((await post([{...e,event_id:'fake',type:'review.recorded',evidence:'human'}])).status,400);
  assert.equal((await post([{...e,data:{title:'collision'}}])).status,400);
});
test('acceptance requires build, independent tests and exact candidate',async t=>{
  const {config,store}=fixture(t),server=createCollector({token:'test-token'});server.listen(0,'127.0.0.1');await once(server,'listening');t.after(()=>new Promise(r=>server.close(r)));config.endpoint='http://127.0.0.1:'+server.address().port;config.token='test-token';const b=store.bind('s',{task_id:'T',title:'EH'});store.emit(b,'candidate.snapshot',{candidate_id:'A',complete:true});await store.flush();
  const review=()=>fetch(config.endpoint+'/api/review',{method:'POST',headers:{Authorization:'Bearer test-token','Content-Type':'application/json'},body:JSON.stringify({run_id:b.run_id,candidate_id:'A',reviewer:'tester',outcome:'accepted'})});
  assert.equal((await review()).status,400);
  store.emit(b,'check.completed',{kind:'build',candidate_id:'A',unchanged:true,result:'command_succeeded'},'tool');store.emit(b,'check.completed',{kind:'test',candidate_id:'A',unchanged:true,result:'passed'},'tool');await store.flush();assert.equal((await review()).status,200);
});
test('wrapper runs a real command and records report against unchanged code',t=>{
  const {dir,config,store}=fixture(t),repo=join(dir,'repo');execFileSync('git',['init','-q',repo]);const git=(...a)=>execFileSync('git',['-C',repo,...a]);git('config','user.email','test@example.invalid');git('config','user.name','Test');writeFileSync(join(repo,'a.js'),'export const x=1;');git('add','.');git('commit','-qm','base');store.bind('s',{task_id:'T',title:'EH'});
  const report=join(dir,'report.json'),script='require("fs").writeFileSync(process.argv[1],JSON.stringify({suite_version:"v1",passed:2,failed:0,not_run:0,skipped:0}))';
  const command=[resolve('bin/audit-run.mjs'),'--session','s','--kind','test','--report',report,'--',process.execPath,'-e',script,report];
  const env={...process.env,DSH_AUDIT_CACHE:config.cacheDir,DSH_AUDIT_WORKSPACE:repo,DSH_AUDIT_MEMBER:'member-test',DSH_AUDIT_CLIENT:'client-test',DSH_AUDIT_ENDPOINT:''};
  const first=spawnSync(process.execPath,command,{env,encoding:'utf8'});assert.equal(first.status,0,first.stderr);assert.equal(pending(store).find(e=>e.type==='check.completed').data.result,'passed');
  const stale=spawnSync(process.execPath,command,{env,encoding:'utf8'});assert.equal(stale.status,2,stale.stderr);
});
