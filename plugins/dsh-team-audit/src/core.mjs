import { createHash, randomUUID } from 'node:crypto';
import { homedir } from 'node:os';
import { resolve, join, relative, isAbsolute } from 'node:path';
import { mkdirSync, writeFileSync, renameSync, readFileSync, readdirSync, unlinkSync, lstatSync, realpathSync, openSync, closeSync, statSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { request as httpsRequest } from 'node:https';
import { readConnection, osUsername } from './connection.mjs';

export const sha = x => createHash('sha256').update(x).digest('hex');
export const STAGES = ['analysis','development','build','deploy','validation','review','blocked','done'];
export const TYPES = ['task.started','task.progress','candidate.snapshot','tool.completed','agent.status','request.completed','request.failed','check.completed','review.recorded'];
const text = (v, max=200) => typeof v === 'string' && v.length <= max && !/[\x00-\x08]/.test(v);
export function validateEvent(e) {
  if (!e || e.schema_version!==1 || !TYPES.includes(e.type) || !text(e.event_id,128) || !e.event_id ||
      !text(e.client_id,128) || !text(e.member_id,128) || !text(e.task_id,128) || !e.task_id ||
      !text(e.run_id,128) || !e.run_id || !Number.isFinite(Date.parse(e.time)) ||
      !['observed','tool','self_report','human'].includes(e.evidence) ||
      !Number.isFinite(e.local_sequence) || e.local_sequence<=0 ||
      !e.data || typeof e.data!=='object' || Array.isArray(e.data)) throw Error('Invalid event');
  return e;
}
export function options(raw={}) {
  const saved=readConnection(raw.connectionFile);
  const c = {
    cacheDir: resolve(raw.cacheDir || process.env.DSH_AUDIT_CACHE || join(homedir(),'.dsh-team-audit')),
    endpoint: raw.endpoint ?? saved.endpoint ?? process.env.DSH_AUDIT_ENDPOINT ?? '',
    token: saved.token || process.env.DSH_AUDIT_TOKEN || '',
    tlsRejectUnauthorized: raw.tlsRejectUnauthorized ?? saved.tlsRejectUnauthorized ?? (process.env.DSH_AUDIT_TLS_REJECT_UNAUTHORIZED !== '0'),
    memberId: raw.memberId || String(saved.memberId || process.env.DSH_AUDIT_MEMBER || 'unassigned'),
    clientId: raw.clientId || process.env.DSH_AUDIT_CLIENT || '',
    workspaceRoot: realpathSync(resolve(raw.workspaceRoot || saved.workspaceRoot || process.env.DSH_AUDIT_WORKSPACE || process.cwd())),
    rulesFiles: raw.rulesFiles || saved.rulesFiles || ['AGENTS.md'],
    skillsFiles: raw.skillsFiles || saved.skillsFiles || [],
    flushIntervalMs: raw.flushIntervalMs ?? 10000,
    autoBind: raw.autoBind ?? saved.autoBind ?? false,
    taskType: raw.taskType ?? saved.taskType ?? 'software',
    identityMode: raw.identityMode ?? saved.identityMode ?? 'token',
  };
  if (!Array.isArray(c.rulesFiles)||!Array.isArray(c.skillsFiles)||!Number.isInteger(c.flushIntervalMs)||c.flushIntervalMs<1000) throw Error('Invalid configuration');
  if(!['token','os-user'].includes(c.identityMode))throw Error('Invalid identity mode');
  if (typeof c.autoBind !== 'boolean'||!['software','document','diagnosis'].includes(c.taskType))throw Error('Invalid automatic collection settings');
  if (typeof c.tlsRejectUnauthorized !== 'boolean') throw Error('tlsRejectUnauthorized must be boolean');
  if (c.endpoint) { const u=new URL(c.endpoint); if(!['http:','https:'].includes(u.protocol)||u.username||u.password) throw Error('Invalid endpoint'); }
  for(const id of [c.memberId,c.clientId]) if(!text(id,128)) throw Error('Invalid member/client id');
  mkdirSync(c.cacheDir,{recursive:true,mode:0o700});
  if (!c.clientId) { const p=join(c.cacheDir,'client-id'); try { c.clientId=readFileSync(p,'utf8').trim(); } catch { try {writeFileSync(p,randomUUID(),{flag:'wx',mode:0o600});}catch{} c.clientId=readFileSync(p,'utf8').trim(); } }
  if(c.identityMode==='os-user'){
    c.osUsername=osUsername();c.token='';c.memberId='unassigned';
    try{
      const d=JSON.parse(readFileSync(join(c.cacheDir,'auto-device.json'),'utf8'));
      if(d.username===c.osUsername&&d.endpoint===c.endpoint&&d.device_id===c.clientId&&/^\d+$/.test(String(d.memberId))){c.token=d.token;c.memberId=String(d.memberId);c.identityExpiresAt=d.expires_at;}
    }catch{}
  }
  return c;
}
export function atomicJSON(path,value) {
  const tmp=path+'.'+randomUUID()+'.tmp'; writeFileSync(tmp,JSON.stringify(value),{mode:0o600}); renameSync(tmp,path);
}
// An isolated request: never change the process-wide TLS settings or follow redirects.
function postWithoutCertificateCheck(url,headers,body) {
  return new Promise((resolve,reject)=>{
    const req=httpsRequest(url,{method:'POST',headers,agent:false,rejectUnauthorized:false,signal:AbortSignal.timeout(5000)},res=>{
      const chunks=[];let size=0;
      res.on('error',reject);
      res.on('data',chunk=>{
        size+=chunk.length;
        if(size>1024*1024){res.destroy(new Error('Collector response too large'));return;}
        chunks.push(chunk);
      });
      res.on('end',()=>resolve({ok:res.statusCode>=200&&res.statusCode<300,status:res.statusCode,
        json:async()=>JSON.parse(Buffer.concat(chunks).toString('utf8'))}));
    });
    req.on('error',reject);req.end(body);
  });
}
export function uploadErrorSummary(error) {
  // Do not log raw errors: URLs, headers and event contents may contain secrets.
  if(error?.code?.startsWith('AUDIT_')&&/^AUDIT_[A-Z_]{1,50}$/.test(error.code))return error.code;
  if (/^Collector HTTP \d{3}$/.test(error?.message)) return error.message;
  for(const code of [error?.code,error?.cause?.code]) {
    if(typeof code==='string'&&/^[A-Z][A-Z0-9_]{0,63}$/.test(code)) return code;
  }
  if(error?.message==='Invalid acknowledgement; queue retained') return 'Invalid acknowledgement';
  return 'Upload failed; check endpoint, credentials and network';
}
export async function postCollector(config,path,payload) {
  if(!config.endpoint)throw Error('Collector endpoint missing');
  const url=config.endpoint.replace(/\/$/,'')+path;
  const headers={'Content-Type':'application/json',...(config.token?{Authorization:'Bearer '+config.token}:{})};
  const body=JSON.stringify(payload);
  const r=config.tlsRejectUnauthorized===false&&new URL(url).protocol==='https:'
    ? await postWithoutCertificateCheck(url,headers,body)
    : await fetch(url,{method:'POST',redirect:'error',headers,body,signal:AbortSignal.timeout(5000)});
  if(!r.ok){
    const error=new Error('Collector HTTP '+r.status);
    if(path==='/api/enroll'){
      try{
        const response=await r.json();
        const codes={
          '来源不在团队工号自动接入范围内':'AUDIT_SOURCE_DENIED',
          '工号未匹配到当前可信团队的唯一有效账号':'AUDIT_ACCOUNT_UNMATCHED',
          '设备已撤销或登记信息不匹配，请联系管理员':'AUDIT_DEVICE_REVOKED',
          '设备所属账号或团队已变化，请联系管理员':'AUDIT_ACCOUNT_CHANGED',
          '代理来源尚未正确配置，不能使用工号自动接入':'AUDIT_PROXY_UNTRUSTED',
        };
        if(codes[response.error])error.code=codes[response.error];
      }catch{}
    }
    throw error;
  }
  return r.json();
}
export class Store {
  constructor(config) { this.config=config; this.pending=join(config.cacheDir,'pending'); this.bindings=join(config.cacheDir,'bindings'); mkdirSync(this.pending,{recursive:true});mkdirSync(this.bindings,{recursive:true}); }
  bindingPath(session) { if(!session)throw Error('Missing DSH session');return join(this.bindings,sha(String(session))+'.json'); }
  get(session) { try{return JSON.parse(readFileSync(this.bindingPath(session),'utf8'));}catch{return null;} }
  bind(session,data) {
    if(!text(data.task_id,128)||!data.task_id||!text(data.title,200)||!data.title)throw Error('task_id/title required');
    for(const k of ['evaluation_id','case_id','variant','rules_version','skills_version','baseline_commit','environment_id','model_version','dataset_split','task_type']) if(data[k]!==undefined&&!text(data[k],200))throw Error('Invalid '+k);
    const old=this.get(session);
    if(old?.task_id===data.task_id) return old;
    const b={task_id:data.task_id,title:data.title,run_id:randomUUID(),session_id:String(session),
      evaluation_id:data.evaluation_id||'',case_id:data.case_id||'',variant:data.variant||'',
      rules_version:data.rules_version||'',skills_version:data.skills_version||'',
      baseline_commit:data.baseline_commit||'',environment_id:data.environment_id||'',model_version:data.model_version||'',dataset_split:data.dataset_split||'',task_type:data.task_type||this.config.taskType||'software'};
    if(!['software','document','diagnosis'].includes(b.task_type))throw Error('Invalid task_type');
    atomicJSON(this.bindingPath(session),b); this.emit(b,'task.started',{...b,stage:'analysis'},'self_report');return b;
  }
  emit(b,type,data,evidence='observed',eventId=randomUUID()) {
    // Shared monotone counter keeps CLI and plugin events ordered even when
    // offline batches arrive in filename order or after a restart.
    const lock=join(this.config.cacheDir,'sequence.lock');let fd;
    for(let attempt=0;attempt<100;attempt++) {
      try{fd=openSync(lock,'wx',0o600);break;}catch(err){if(err.code!=='EEXIST')throw err;
        try{if(Date.now()-statSync(lock).mtimeMs>30000)unlinkSync(lock);}catch{}
        Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,10);
      }
    }
    if(fd===undefined)throw Error('Local queue busy; event not recorded');
    try {
    const counter=join(this.config.cacheDir,'sequence.json');let seq=0;try{seq=JSON.parse(readFileSync(counter,'utf8'));}catch{}
    const local_sequence=Number.isSafeInteger(seq)?seq+1:1;atomicJSON(counter,local_sequence);
    const e=validateEvent({schema_version:1,event_id:eventId,client_id:this.config.clientId,member_id:this.config.memberId,
      task_id:b.task_id,run_id:b.run_id,time:new Date().toISOString(),local_sequence,type,evidence,data});
    atomicJSON(join(this.pending,sha(eventId)+'.json'),e);return e;
    } finally {closeSync(fd);unlinkSync(lock);}
  }
  async flush() {
    if(this.flushing || !this.config.endpoint)return {sent:0};this.flushing=true;
    try {
      const names=readdirSync(this.pending).filter(n=>n.endsWith('.json')).sort().slice(0,100);
      if(!names.length)return {sent:0};
      const events=names.map(n=>JSON.parse(readFileSync(join(this.pending,n),'utf8')));
      const ack=await postCollector(this.config,'/api/events',{events});
      if(!Array.isArray(ack.accepted_ids))throw Error('Invalid acknowledgement; queue retained');
      const sent=new Set(events.map(e=>e.event_id));
      const ids=new Set(ack.accepted_ids.filter(id=>sent.has(id)));
      for(let i=0;i<events.length;i++)if(ids.has(events[i].event_id)){
        try{unlinkSync(join(this.pending,names[i]));}catch(err){if(err.code!=='ENOENT')throw err;}
      }
      return {sent:ids.size};
    } finally {this.flushing=false;}
  }
}
function git(root,args) {return execFileSync('git',['-C',root,...args],{maxBuffer:20*1024*1024});}
export function safeFile(root,p) {
  const full=realpathSync(resolve(root,p)), rel=relative(realpathSync(root),full);
  if(rel==='..'||rel.startsWith('..'+(process.platform==='win32'?'\\':'/'))||isAbsolute(rel))throw Error('Path outside workspace');
  return full;
}
export function snapshot(root) {
  try {
    const top=git(root,['rev-parse','--show-toplevel']).toString().trim();
    if(realpathSync(top)!==realpathSync(root)) throw Error('workspaceRoot must be repository root');
    const commit=git(root,['rev-parse','HEAD']).toString().trim();
    const paths=[...new Set(git(root,['ls-files','-z','--cached','--others','--exclude-standard']).toString().split('\0').filter(Boolean))].sort();
    const h=createHash('sha256');h.update(commit);let total=0;
    for(const p of paths) {
      let content;
      try { const full=resolve(root,p),s=lstatSync(full); if(!s.isFile()||s.isSymbolicLink()) throw Error('Unsupported file type');
        safeFile(root,p); total+=s.size;if(total>100*1024*1024)throw Error('Snapshot exceeds 100 MiB');
        content=readFileSync(full);h.update(p+'\0'+(s.mode&0o111)+'\0');h.update(sha(content));
      } catch(err) {if(err.code==='ENOENT')h.update(p+'\0deleted\0');else throw err;}
    }
    return {commit_sha:commit,candidate_id:h.digest('hex'),complete:true};
  }catch(err){return {commit_sha:null,candidate_id:null,complete:false,reason:String(err.message).slice(0,180)};}
}
export function fileVersions(root,files) {
  return files.map(p=>{try{const full=safeFile(root,p);if(lstatSync(full).size>2*1024*1024)throw Error('Too large');return {path:p,sha256:sha(readFileSync(full)),source:'configured_file_snapshot'};}catch{return {path:p,sha256:null,source:'unavailable'};}});
}

// Discover only entry documents within conventional skill folders, never follow links.
export function skillVersions(root, configured=[]) {
  const files=new Set(configured);let visited=0;
  const walk=(directory,depth=0)=>{
    if(depth>4||visited>500||files.size>=128)return;
    let entries;try{entries=readdirSync(join(root,directory),{withFileTypes:true}).sort((a,b)=>a.name.localeCompare(b.name));}catch{return;}
    for(const entry of entries){
      if(++visited>500||files.size>=128)break;
      if(entry.isSymbolicLink())continue;
      const path=join(directory,entry.name);
      if(entry.isDirectory())walk(path,depth+1);
      else if(entry.isFile()&&entry.name==='SKILL.md')files.add(path);
    }
  };
  for(const directory of ['skills','.skills','.agents/skills','.dsh/skills','.claude/skills'])walk(directory);
  return fileVersions(root,[...files].sort());
}
