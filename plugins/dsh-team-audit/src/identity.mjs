import { randomBytes } from 'node:crypto';
import { hostname } from 'node:os';
import { join } from 'node:path';
import { readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { atomicJSON, postCollector } from './core.mjs';

export async function enroll(config) {
  if(config.identityMode!=='os-user')throw Error('Unsupported identity mode');
  const path=join(config.cacheDir,'auto-device.json');
  const pending=()=>{try{return readdirSync(join(config.cacheDir,'pending')).filter(n=>n.endsWith('.json'));}catch{return [];}};
  let device;
  try{device=JSON.parse(readFileSync(path,'utf8'));}catch{}
  if(device&&(device.protocol_version!==2||device.username!==config.osUsername||device.endpoint!==config.endpoint)&&pending().length){
    const e=new Error('Existing queue belongs to another identity');e.code='AUDIT_IDENTITY_PENDING';throw e;
  }
  if(!device||device.protocol_version!==2||device.username!==config.osUsername||device.endpoint!==config.endpoint||device.device_id!==config.clientId){
    device={protocol_version:2,username:config.osUsername,endpoint:config.endpoint,device_id:config.clientId,token:randomBytes(32).toString('hex')};
    // Save the proof before registration so a lost response can be retried idempotently.
    if(!device.memberId){
      try{writeFileSync(path,JSON.stringify(device),{flag:'wx',mode:0o600});}
      catch(error){if(error.code!=='EEXIST')throw error;const prior=JSON.parse(readFileSync(path,'utf8'));
        if(prior.protocol_version===2&&prior.username===device.username&&prior.endpoint===device.endpoint&&prior.device_id===device.device_id)device=prior;
        else atomicJSON(path,device);}
    }
  }
  const response=await postCollector({...config,token:''},'/api/enroll',{employee_id:config.osUsername,device_id:config.clientId,device_token:device.token,label:('DSH · '+hostname()).slice(0,80)});
  if(response.ok!==true||response.employee_id!==config.osUsername||!/^\d+$/.test(String(response.member_id)))throw Error('Invalid registration acknowledgement');
  for(const name of pending()){
    const event=JSON.parse(readFileSync(join(config.cacheDir,'pending',name),'utf8'));
    if(event.member_id!==String(response.member_id)){const e=new Error('Queue identity mismatch');e.code='AUDIT_IDENTITY_PENDING';throw e;}
  }
  device.memberId=String(response.member_id);device.expires_at=response.expires_at;
  atomicJSON(path,device);config.memberId=device.memberId;config.token=device.token;config.identityExpiresAt=device.expires_at;
}
