import { enroll } from './identity.mjs';
import { relative, isAbsolute } from 'node:path';
import { realpathSync, readdirSync } from 'node:fs';
import { Store, options, snapshot, fileVersions, skillVersions, STAGES, uploadErrorSummary, postCollector, sha } from './core.mjs';
export const name='team-audit';
export const inject=['tools','sessions'];
// Cordis Standard Schema contract; no runtime dependency or framework duplication.
export const Config={'~standard':{version:1,vendor:'team-audit',validate(value){try{return {value:options(value||{})};}catch(e){return {issues:[{message:e.message}]};}}}};
const sessionId=agent=>agent?.session?.id;
const str={type:'string'};
export function apply(ctx,raw={}) {
  const config=options(raw), store=new Store(config);
  let writeError=false;
  const safe=fn=>{try{return fn();}catch{if(!writeError){console.warn('[team-audit] local collection failed; check cache directory');writeError=true;}return undefined;}};
  const snapshots=new Map(),awaitingIdentity=new Map();
  let lastUploadError='',lastHeartbeat=0,identityChecked=false,ticking=false;
  const capture=(b,force=false)=>{
    const previous=snapshots.get(b.run_id);
    if(!force&&previous&&Date.now()-previous.time<10000)return previous.value;
    const value={...snapshot(config.workspaceRoot),rules:fileVersions(config.workspaceRoot,config.rulesFiles),skills:skillVersions(config.workspaceRoot,config.skillsFiles)};
    if(force||!previous||JSON.stringify(previous.value)!==JSON.stringify(value))store.emit(b,'candidate.snapshot',value);
    snapshots.set(b.run_id,{time:Date.now(),value});return value;
  };
  const binding=agent=>{
    const session=agent?.session;
    if(!session?.id)return null;
    if(!identityChecked){
      if(config.autoBind&&session.header?.cwd&&awaitingIdentity.size<50){
        const rel=relative(config.workspaceRoot,realpathSync(session.header.cwd));
        if(rel!=='..'&&!rel.startsWith('..\\')&&!rel.startsWith('../')&&!isAbsolute(rel))awaitingIdentity.set(session.id,{id:session.id,header:{cwd:session.header.cwd}});
      }
      return null;
    }
    const old=store.get(session.id);if(old)return old;
    if(!config.autoBind||!session.header?.cwd)return null;
    const rel=relative(config.workspaceRoot,realpathSync(session.header.cwd));
    if(rel==='..'||rel.startsWith('..\\')||rel.startsWith('../')||isAbsolute(rel))return null;
    const b=store.bind(session.id,{task_id:'AUTO-'+sha(String(session.id)).slice(0,12),title:'自动采集 · '+({software:'软件开发',document:'文档修改',diagnosis:'问题定位'}[config.taskType]),task_type:config.taskType});
    capture(b);return b;
  };
  const emit=(agent,type,data,evidence='observed',id)=>safe(()=>{const b=binding(agent);if(b)store.emit(b,type,data,evidence,id);});
  const tools=[
    {name:'audit_task_start',description:'关联当前会话与开发任务或评测问题。不会代表人类确认验收。同一任务重复调用恢复原 run。',
      properties:{task_id:str,title:str,evaluation_id:str,case_id:str,variant:str,rules_version:str,skills_version:str,baseline_commit:str,environment_id:str,model_version:str,dataset_split:str,task_type:{type:'string',enum:['software','document','diagnosis']}},required:['task_id','title'],
      execute(args,exec){if(!identityChecked)throw Error('Automatic account registration is pending; call audit_status');const b=store.bind(sessionId(exec.agent),{task_type:config.taskType,...args});return {...b,wrapper:'node <安装目录>/bin/audit-run.mjs --session '+b.session_id+' --kind build -- <原编译命令>',note:'rules/skills version 是声明；文件哈希另存，不表示实际加载。'};}},
    {name:'audit_progress',description:'上报阶段、阻塞与下一步，全部标记 AI 自述，不会自动验收通过。',
      properties:{stage:{type:'string',enum:STAGES},blocker:str,next_step:str},required:['stage'],
      execute(args,exec){if(!STAGES.includes(args.stage))throw Error('Invalid stage');for(const k of ['blocker','next_step'])if(args[k]!==undefined&&(typeof args[k]!=='string'||args[k].length>500))throw Error('Invalid '+k);
        const b=binding(exec.agent);if(!b)throw Error('Call audit_task_start first');store.emit(b,'task.progress',args,'self_report');return {recorded:true,evidence:'self_report'};}},
    {name:'audit_snapshot',description:'记录配置的工程根目录代码快照和规则、Skills 文件哈希。不上传源码，不宣称实际调用 Skill。',properties:{},required:[],
      execute(args,exec){const b=binding(exec.agent);if(!b)throw Error('Call audit_task_start first');return capture(b,true);}},
    {name:'audit_status',description:'查看采集连接、待传数量和最近错误，不返回凭证。',properties:{},required:[],
      execute(_args,exec){const b=store.get(sessionId(exec.agent));return {bound:!!b,task_id:b?.task_id||null,session_id:b?.session_id||null,run_id:b?.run_id||null,cacheDir:config.cacheDir,
        pending:readdirSync(store.pending).filter(n=>n.endsWith('.json')).length,configured:!!config.endpoint&&!!config.token,
        autoBind:config.autoBind,taskType:config.taskType,identityMode:config.identityMode,osUsername:config.osUsername||null,memberId:identityChecked?config.memberId:null,identityReady:identityChecked,last_error:lastUploadError||null,
        collectionMode:'metadata-only',modifiesWorkspace:false,runsValidationAutomatically:false};}},
  ];
  for(const t of tools)ctx.tools.register({name:t.name,description:t.description,
    parameters:{type:'object',properties:t.properties,required:t.required,additionalProperties:false},
    output:{schema:{type:'object'},render:(_a,v)=>[{type:'text',text:JSON.stringify(v)}]},
    async execute(args,exec){if(!args||typeof args!=='object'||Array.isArray(args))throw Error('Invalid arguments');return t.execute(args,exec);}});
  ctx.on('tools/result',(exec,result)=>{emit(exec.agent,'tool.completed',{tool_name:exec.name,call_id:exec.callId,is_error:!!result.isError,
    error_code:result.error?.info?.code||null},'tool');safe(()=>{const b=binding(exec.agent);if(b&&config.autoBind)capture(b);});});
  ctx.on('agent/status',({agent,status})=>{emit(agent,'agent.status',{status});});
  // Only sanitized facts: never copy messages, prompts, tool args/output, credentials.
  ctx.on('session/event',(session,event)=>safe(()=>{
    const b=binding({session});if(!b)return;
    if(!['assistant/message','assistant/attempt'].includes(event.type))return;
    const d=event.data||{},usage=d.usage;
    const data={turn:d.turn,step:d.step,interrupted:!!d.interrupted};
    if(usage){for(const k of ['inputTokens','outputTokens','totalTokens'])if(Number.isFinite(usage[k]))data[k]=usage[k];}
    data.session_seq=event.seq;
    store.emit(b,event.type==='assistant/attempt'?'request.failed':'request.completed',data,'observed');
  }));
  const tick=async()=>{
    if(ticking)return;ticking=true;
    try{
      if(config.identityMode==='os-user'&&config.identityExpiresAt&&Date.parse(config.identityExpiresAt)<=Date.now()+86400000)identityChecked=false;
      if(!identityChecked){await enroll(config);identityChecked=true;for(const session of awaitingIdentity.values())safe(()=>binding({session}));awaitingIdentity.clear();console.log('[team-audit] OS account linked to TeamMeeting member '+config.memberId);}
      const result=await store.flush();
      if(result.sent>0){console.log('[team-audit] uploaded '+result.sent+' events');lastUploadError='';}
    }catch(error){
      const reason=uploadErrorSummary(error);
      if(reason!==lastUploadError)console.warn('[team-audit] upload failed: '+reason+'; pending retained');
      lastUploadError=reason;
    }
    if(config.endpoint&&config.token&&Date.now()-lastHeartbeat>=60000){
      lastHeartbeat=Date.now();
      try{await postCollector(config,'/api/heartbeat',{pending:readdirSync(store.pending).filter(n=>n.endsWith('.json')).length,version:'0.4.1',last_error:lastUploadError});}
      catch(error){const reason=uploadErrorSummary(error);if(reason!==lastUploadError)console.warn('[team-audit] connection check failed: '+reason);lastUploadError=reason;}
    }
    ticking=false;
  };
  ctx.effect(()=>{if(config.identityMode==='os-user')void tick();const timer=setInterval(()=>{void tick();},config.flushIntervalMs);timer.unref();return ()=>{clearInterval(timer);snapshots.clear();awaitingIdentity.clear();};});
  if(!config.endpoint)console.warn('[team-audit] endpoint is empty; upload disabled');
  if(config.tlsRejectUnauthorized===false)console.log('[team-audit] collector certificate verification disabled');
  console.log('[team-audit] loaded; metadata only; '+(config.autoBind?'automatic collection limited to configured workspace':'manual task binding'));
}
