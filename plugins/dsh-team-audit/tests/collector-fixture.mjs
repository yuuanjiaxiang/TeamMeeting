import {createServer} from 'node:http';
import {once} from 'node:events';
export async function collectorFixture(t){
 const server=createServer(async(req,res)=>{
  const chunks=[];for await(const c of req)chunks.push(c);const body=JSON.parse(Buffer.concat(chunks));
  res.setHeader('Content-Type','application/json');
  if(req.headers['x-team-audit-protocol']!=='2'){res.statusCode=426;res.end('{}');return;}
  if(req.url.endsWith('/enroll'))res.end(JSON.stringify({ok:true,employee_id:body.employee_id,member_id:'42'}));
  else if(req.url.endsWith('/events')){res.statusCode=503;res.end('{}');} // Keep events locally for assertions.
  else res.end(JSON.stringify({ok:true,member_id:'42'}));
 });server.listen(0,'127.0.0.1');await once(server,'listening');t.after(()=>new Promise(r=>server.close(r)));
 return 'http://127.0.0.1:'+server.address().port+'/api/ai-audit';
}
export async function waitIdentity(tools,session){
 for(let i=0;i<100;i++){
  if((await tools.get('audit_status').execute({},{agent:{session}})).identityReady)return;
  await new Promise(r=>setTimeout(r,10));
 }
 throw Error('Registration did not finish');
}
