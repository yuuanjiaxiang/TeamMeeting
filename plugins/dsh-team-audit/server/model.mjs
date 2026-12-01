import { validateEvent } from '../src/core.mjs';
export function summarize(events) {
  const runs=new Map();
  for(const e of [...events].sort((a,b)=>a.local_sequence-b.local_sequence)) {
    validateEvent(e);let r=runs.get(e.run_id);
    if(!r){r={run_id:e.run_id,task_id:e.task_id,member_id:e.member_id,title:e.task_id,stage:'unknown',checks:[],events:[],review:null,candidate_id:null};runs.set(e.run_id,r);}
    if(r.task_id!==e.task_id||r.member_id!==e.member_id)throw Error('Run identity mismatch');
    if(e.type!=='review.recorded'){if(r.client_id&&r.client_id!==e.client_id)throw Error('Run client mismatch');r.client_id=e.client_id;}
    r.events.push(e);r.last_seen=e.time;
    if(e.type==='task.started')Object.assign(r,Object.fromEntries(['title','evaluation_id','case_id','variant','rules_version','skills_version'].map(k=>[k,e.data[k]||''])));
    if(e.type==='task.progress'){r.stage=e.data.stage;r.blocker=e.data.blocker||'';r.next_step=e.data.next_step||'';}
    if(e.type==='candidate.snapshot') {r.candidate_id=e.data.complete?e.data.candidate_id:null;r.snapshot=e.data;}
    if(e.type==='check.completed')r.checks.push({...e.data,local_sequence:e.local_sequence});
    if(e.type==='review.recorded')r.review={...e.data,time:e.time,local_sequence:e.local_sequence};
  }
  for(const r of runs.values()) {
    r.valid_checks=r.checks.filter(c=>r.candidate_id&&c.candidate_id===r.candidate_id&&c.unchanged);
    r.test=r.valid_checks.filter(c=>c.kind==='test').at(-1);
    r.build=r.valid_checks.filter(c=>c.kind==='build').at(-1);
    const checkedAfterReview=r.review&&r.checks.some(c=>c.local_sequence>r.review.local_sequence);
    r.status=r.review?.candidate_id===r.candidate_id&&r.candidate_id&&!checkedAfterReview?r.review.outcome:r.review?'stale':'unreviewed';
    r.request_errors=r.events.filter(e=>e.type==='request.failed').length;
  }
  return [...runs.values()];
}
