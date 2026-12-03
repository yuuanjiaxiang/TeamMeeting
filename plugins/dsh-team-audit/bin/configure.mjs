#!/usr/bin/env node
import { enroll } from '../src/identity.mjs';
import { mkdirSync, writeFileSync, renameSync, chmodSync, realpathSync, existsSync, readdirSync, statSync } from 'node:fs';
import { dirname, resolve, join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { homedir } from 'node:os';
import { randomUUID } from 'node:crypto';
import { readConnection, connectionPath } from '../src/connection.mjs';
import { postCollector, uploadErrorSummary, options } from '../src/core.mjs';
export async function configure(file,workspace,destination=connectionPath()) {
  const value=readConnection(resolve(file));
  if(value.identityMode!=='os-user'&&!value.token)throw Error('Choose an exported connection file');
  const previous=readConnection(destination);
  const oldToken=previous.token||process.env.DSH_AUDIT_TOKEN;
  const cache=process.env.DSH_AUDIT_CACHE||join(homedir(),'.dsh-team-audit');
  if(oldToken&&oldToken!==value.token&&existsSync(join(cache,'pending'))&&readdirSync(join(cache,'pending')).some(f=>f.endsWith('.json')))throw Error('Pending events require the original credential');
  const workspaceRoot=realpathSync(resolve(workspace));
  if(!statSync(workspaceRoot).isDirectory())throw Error('Workspace must be a directory');
  const config={...value,workspaceRoot,autoBind:true};
  mkdirSync(dirname(destination),{recursive:true,mode:0o700});
  const temporary=destination+'.'+randomUUID()+'.tmp';
  writeFileSync(temporary,JSON.stringify(config,null,2),{mode:0o600});renameSync(temporary,destination);chmodSync(destination,0o600);
  try {
    const runtime=value.identityMode==='os-user'?options({connectionFile:resolve(file),workspaceRoot,autoBind:true}):config;
    if(runtime.identityMode==='os-user')await enroll(runtime);
    const response=await postCollector(runtime,'/api/heartbeat',{pending:0,version:'0.3.1',last_error:''});
    if(response.member_id!==String(runtime.memberId))throw Error('Member mismatch');
    return {saved:true,connected:true};
  } catch(error) {return {saved:true,connected:false,error:uploadErrorSummary(error)};}
}
if(process.argv[1]&&import.meta.url===pathToFileURL(resolve(process.argv[1])).href) {
  if(!process.argv[2]||!process.argv[3]){console.error('Select connection file and workspace directory');process.exitCode=1;}
  else configure(process.argv[2],process.argv[3]).then(result=>{
    const hints={AUDIT_SOURCE_DENIED:'请管理员在团队接入设置中启用实际来源网段。',AUDIT_ACCOUNT_UNMATCHED:'请核对系统工号、登录账号、账号状态及所属团队。',AUDIT_DEVICE_REVOKED:'设备已撤销或登记不一致，请联系管理员。',AUDIT_PROXY_UNTRUSTED:'请检查服务端既有可信代理配置。',AUDIT_IDENTITY_PENDING:'先用原账号与原配置补传旧队列，不要改写事件归属。'};
    console.log(result.connected?'配置已导入，账号连接正常。重启 DSH 后开始采集。':'配置已保存，连接暂不可用：'+result.error+'。'+(hints[result.error]||'请检查服务地址、账号权限与网络，并确认新版 TeamMeeting 已部署。'));
  }).catch(()=>{console.error('无法导入：请检查接入文件和目录；如更换凭证，须先用原配置完成待传事件补传。');process.exitCode=1;});
}
