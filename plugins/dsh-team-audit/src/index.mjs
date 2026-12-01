import { Store, options, snapshot, fileVersions, STAGES } from './core.mjs';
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
  const binding=agent=>store.get(sessionId(agent));
  const emit=(agent,type,data,evidence='observed',id)=>safe(()=>{const b=binding(agent);if(b)store.emit(b,type,data,evidence,id);});
  const tools=[
    {name:'audit_task_start',description:'关联当前会话与开发任务或评测问题。不会代表人类确认验收。同一任务重复调用恢复原 run。',
      properties:{task_id:str,title:str,evaluation_id:str,case_id:str,variant:str,rules_version:str,skills_version:str,baseline_commit:str,environment_id:str,model_version:str,dataset_split:str},required:['task_id','title'],
      execute(args,exec){const b=store.bind(sessionId(exec.agent),args);return {...b,wrapper:'node <安装目录>/bin/audit-run.mjs --session '+b.session_id+' --kind build -- <原编译命令>',note:'rules/skills version 是声明；文件哈希另存，不表示实际加载。'};}},
    {name:'audit_progress',description:'上报阶段、阻塞与下一步，全部标记 AI 自述，不会自动验收通过。',
      properties:{stage:{type:'string',enum:STAGES},blocker:str,next_step:str},required:['stage'],
      execute(args,exec){if(!STAGES.includes(args.stage))throw Error('Invalid stage');for(const k of ['blocker','next_step'])if(args[k]!==undefined&&(typeof args[k]!=='string'||args[k].length>500))throw Error('Invalid '+k);
        const b=binding(exec.agent);if(!b)throw Error('Call audit_task_start first');store.emit(b,'task.progress',args,'self_report');return {recorded:true,evidence:'self_report'};}},
    {name:'audit_snapshot',description:'记录配置的工程根目录代码快照和规则、Skills 文件哈希。不上传源码，不宣称实际调用 Skill。',properties:{},required:[],
      execute(args,exec){const b=binding(exec.agent);if(!b)throw Error('Call audit_task_start first');const value={...snapshot(config.workspaceRoot),rules:fileVersions(config.workspaceRoot,config.rulesFiles),skills:fileVersions(config.workspaceRoot,config.skillsFiles)};store.emit(b,'candidate.snapshot',value);return value;}},
  ];
  for(const t of tools)ctx.tools.register({name:t.name,description:t.description,
    parameters:{type:'object',properties:t.properties,required:t.required,additionalProperties:false},
    output:{schema:{type:'object'},render:(_a,v)=>[{type:'text',text:JSON.stringify(v)}]},
    async execute(args,exec){if(!args||typeof args!=='object'||Array.isArray(args))throw Error('Invalid arguments');return t.execute(args,exec);}});
  ctx.on('tools/result',(exec,result)=>{emit(exec.agent,'tool.completed',{tool_name:exec.name,call_id:exec.callId,is_error:!!result.isError,
    error_code:result.error?.info?.code||null},'tool');});
  ctx.on('agent/status',({agent,status})=>{emit(agent,'agent.status',{status});});
  // Only sanitized facts: never copy messages, prompts, tool args/output, credentials.
  ctx.on('session/event',(session,event)=>safe(()=>{
    const b=store.get(session.id);if(!b)return;
    if(!['assistant/message','assistant/attempt'].includes(event.type))return;
    const d=event.data||{},usage=d.usage;
    const data={turn:d.turn,step:d.step,interrupted:!!d.interrupted};
    if(usage){for(const k of ['inputTokens','outputTokens','totalTokens'])if(Number.isFinite(usage[k]))data[k]=usage[k];}
    data.session_seq=event.seq;
    store.emit(b,event.type==='assistant/attempt'?'request.failed':'request.completed',data,'observed');
  }));
  ctx.effect(()=>{const timer=setInterval(()=>{void store.flush().catch(()=>{});},config.flushIntervalMs);timer.unref();return ()=>{clearInterval(timer);};});
  console.log('[team-audit] loaded; metadata collection only; unbound sessions excluded');
}
