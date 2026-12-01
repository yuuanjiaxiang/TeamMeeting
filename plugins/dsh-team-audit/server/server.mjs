import { createServer } from 'node:http';
import { DatabaseSync } from 'node:sqlite';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { randomUUID, timingSafeEqual } from 'node:crypto';
import { pathToFileURL } from 'node:url';
import { validateEvent } from '../src/core.mjs';
import { summarize } from './model.mjs';

export function createCollector({dbPath,token='',host='127.0.0.1'}={}) {
  if(!token)throw Error('Set DSH_AUDIT_TOKEN before starting');
  if(!['127.0.0.1','localhost','::1'].includes(host)&&token.length<24)throw Error('Network deployment requires token >=24 characters');
  const db=new DatabaseSync(dbPath||':memory:');db.exec('PRAGMA journal_mode=WAL; CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, value TEXT NOT NULL);');
  const insert=db.prepare('INSERT OR IGNORE INTO events(id,value) VALUES (?,?)');
  const all=()=>db.prepare('SELECT value FROM events ORDER BY rowid').all().map(r=>JSON.parse(r.value));
  const authorized=req=>{const a=Buffer.from(req.headers.authorization||''),b=Buffer.from('Bearer '+token);return a.length===b.length&&timingSafeEqual(a,b);};
  const json=(res,status,value)=>{res.writeHead(status,{'Content-Type':'application/json;charset=utf-8','Cache-Control':'no-store','X-Content-Type-Options':'nosniff'});res.end(JSON.stringify(value));};
  const body=async req=>{let s='',size=0;for await(const chunk of req){size+=chunk.length;if(size>1024*1024)throw Error('Request too large');s+=chunk.toString();}return JSON.parse(s);};
  const server=createServer(async(req,res)=>{
    try {
      const path=new URL(req.url,'http://localhost').pathname;
      if(req.method==='GET'&&path==='/'){res.writeHead(200,{'Content-Type':'text/html;charset=utf-8','Content-Security-Policy':"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",'X-Content-Type-Options':'nosniff'});return res.end(readFileSync(new URL('./index.html',import.meta.url)));}
      if(!authorized(req))return json(res,401,{error:'Unauthorized'});
      if(req.method==='POST'&&path==='/api/events'){
        const {events}=await body(req);if(!Array.isArray(events)||events.length>100)throw Error('Expected <=100 events');
        // Clients cannot submit a human-review event; reviewer action is separate.
        for(const e of events){validateEvent(e);if(e.type==='review.recorded'||e.evidence==='human')throw Error('Human review cannot arrive through client events');}
        db.exec('BEGIN');try{for(const e of events){const prior=db.prepare('SELECT value FROM events WHERE id=?').get(e.event_id);if(prior&&prior.value!==JSON.stringify(e))throw Error('Event id collision');insert.run(e.event_id,JSON.stringify(e));}summarize(all());db.exec('COMMIT');}catch(e){db.exec('ROLLBACK');throw e;}
        return json(res,200,{accepted_ids:events.map(e=>e.event_id)});
      }
      if(req.method==='GET'&&path==='/api/runs')return json(res,200,{runs:summarize(all())});
      if(req.method==='POST'&&path==='/api/review'){
        const d=await body(req),r=summarize(all()).find(x=>x.run_id===d.run_id);
        if(!r||!['accepted','rejected'].includes(d.outcome)||typeof d.reviewer!=='string'||!d.reviewer.trim()||d.reviewer.length>100)throw Error('Invalid review');
        if(!r.candidate_id||r.candidate_id!==d.candidate_id)throw Error('Candidate changed or missing; refresh snapshot');
        if(d.outcome==='accepted'&&(!r.test||r.test.result!=='passed'||r.build?.result!=='command_succeeded'))throw Error('Need current candidate build and independent tests before acceptance');
        const e={schema_version:1,event_id:randomUUID(),client_id:'collector',member_id:r.member_id,task_id:r.task_id,run_id:r.run_id,time:new Date().toISOString(),local_sequence:Math.max(...r.events.map(e=>e.local_sequence))+0.001,type:'review.recorded',evidence:'human',
          data:{outcome:d.outcome,reviewer:d.reviewer.trim(),candidate_id:r.candidate_id,note:String(d.note||'').slice(0,500)}};
        insert.run(e.event_id,JSON.stringify(e));return json(res,200,{recorded:true});
      }
      json(res,404,{error:'Not found'});
    }catch(e){json(res,400,{error:e.message});}
  });
  server.on('close',()=>db.close());return server;
}
if(process.argv[1]&&import.meta.url===pathToFileURL(resolve(process.argv[1])).href){
  const dir=resolve(process.env.DSH_AUDIT_SERVER_DATA||'./audit-data');mkdirSync(dir,{recursive:true});
  const host=process.env.DSH_AUDIT_HOST||'127.0.0.1',port=Number(process.env.DSH_AUDIT_PORT||8790);
  createCollector({dbPath:join(dir,'events.sqlite'),token:process.env.DSH_AUDIT_TOKEN,host}).listen(port,host,()=>console.log('Team audit dashboard: http://'+host+':'+port));
}
