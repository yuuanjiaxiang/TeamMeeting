import { homedir, userInfo } from 'node:os';
import { join } from 'node:path';
import { readFileSync, existsSync } from 'node:fs';
export const connectionPath=()=>join(homedir(),'.dsh-team-audit','connection.json');
export function readConnection(path=connectionPath()) {
  if(!existsSync(path))return {};
  const value=JSON.parse(readFileSync(path,'utf8'));
  if(!value||value.schema_version!==1||typeof value.endpoint!=='string'||!['token','os-user'].includes(value.identityMode||'token'))throw Error('Invalid connection file');
  if(value.identityMode!=='os-user'&&(typeof value.token!=='string'||!value.token||!/^\d+$/.test(String(value.memberId))))throw Error('Invalid connection file');
  const url=new URL(value.endpoint);
  if(!['http:','https:'].includes(url.protocol)||url.username||url.password||url.search||url.hash)throw Error('Invalid collector endpoint');
  if(value.taskType!==undefined&&!['software','document','diagnosis'].includes(value.taskType))throw Error('Invalid task type');
  if(value.autoBind!==undefined&&typeof value.autoBind!=='boolean')throw Error('Invalid automatic collection setting');
  for(const key of ['rulesFiles','skillsFiles'])if(value[key]!==undefined&&(!Array.isArray(value[key])||value[key].length>128||value[key].some(p=>typeof p!=='string'||p.length>500)))throw Error('Invalid capability paths');
  if(value.tlsRejectUnauthorized!==undefined&&typeof value.tlsRejectUnauthorized!=='boolean')throw Error('Invalid TLS configuration');
  return value;
}

export function osUsername() {
  const raw=process.env.USERNAME||process.env.USER||userInfo().username;
  const value=String(raw).trim().split('\\').at(-1).toLowerCase();
  if(!/^[a-z0-9][a-z0-9._-]{0,79}$/.test(value))throw Error('Invalid OS account name');
  return value;
}
