"""Scoped AI audit API. Collector credentials cannot read data or approve work."""
import datetime as dt
import hashlib
import json
import secrets
import re

from ..common import AppError, connect, now_iso, read_json
from ..database import write_audit
from ..ai_audit import validate_event, project, gate, run_payload, compare_runs, text, FIELDS
from ..ai_audit_identity import account_name
from ..ai_audit_insights import default_policy, insights, ab_compare, experiments, TASK_TYPES
from ..ai_audit_package import onboarding_package, cpd_package


class AiAuditHandlerMixin:
    def audit_body(self):
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            raise AppError(400, '无效请求长度')
        if not 0 < size <= 1024 * 1024:
            raise AppError(413, '请求体限制为 1 MiB')
        body = read_json(self)
        if not isinstance(body, dict):
            raise AppError(400, '请求体必须为对象')
        return body

    def audit_scope(self, conn, user):
        selected = self.organization_context(conn, user)['selected']
        if not selected:
            raise AppError(403, '未指定团队')
        return selected['id']

    def audit_run(self, conn, key, user, org):
        row = conn.execute('SELECT r.*,u.display_name AS member_name FROM ai_audit_runs r JOIN users u ON u.id=r.user_id WHERE r.id=? AND r.org_id=?', (key, org)).fetchone()
        if not row or (user['role'] != 'admin' and row['user_id'] != user['id']):
            raise AppError(404, '任务不存在或不可访问')
        return row

    def route_ai_audit(self, method, path, query):
        if path == '/api/ai-audit/api/enroll' and method == 'POST':
            return self.audit_enroll()
        if path == '/api/ai-audit/api/heartbeat' and method == 'POST':
            return self.audit_heartbeat()
        if path == '/api/ai-audit/api/events' and method == 'POST':
            return self.audit_ingest()
        user = self.current_user()
        action = {'GET': 'view', 'POST': 'create', 'PATCH': 'edit', 'DELETE': 'delete'}.get(method, 'view')
        self.require_module(user, 'ai-audit', action)
        body = self.audit_body() if method in ('POST', 'PATCH') else {}
        with connect() as conn:
            if method != 'GET':
                conn.execute('BEGIN IMMEDIATE')
            org = self.audit_scope(conn, user)
            if path == '/api/ai-audit/cpd-package' and method == 'GET':
                return cpd_package(query.get('endpoint', [''])[0], query.get('verify_tls', ['true'])[0] != 'false')
            if path == '/api/ai-audit/package' and method == 'GET':
                return onboarding_package(query.get('endpoint', [''])[0], query.get('task_type', ['software'])[0], query.get('verify_tls', ['true'])[0] != 'false')
            if path == '/api/ai-audit/templates':
                if method == 'GET':
                    return {'templates': [self.audit_template(conn, org, kind) for kind in TASK_TYPES]}
                if method == 'POST':
                    if user['role'] != 'admin':
                        raise AppError(403, '仅管理员可配置团队出口模板')
                    kind = body.get('task_type')
                    if kind not in TASK_TYPES:
                        raise AppError(400, '未知任务类型')
                    current = self.audit_template(conn, org, kind)
                    if body.get('version') != current['template_version']:
                        raise AppError(409, '模板已变化，请刷新后重试')
                    suite = text(body.get('suite_version'), '测试集版本', 200, True)
                    ids = body.get('case_ids')
                    checks = body.get('required_checks')
                    if not isinstance(ids, list) or not 1 <= len(ids) <= 100:
                        raise AppError(400, '需要1至100个必跑用例')
                    if not isinstance(checks, list) or 'test' not in checks or any(k not in ('build', 'deploy', 'test') for k in checks):
                        raise AppError(400, '出口必须包含验证环节')
                    policy = {**default_policy(kind), 'template_version': current['template_version'] + 1,
                              'suite_version': suite, 'case_ids': list(dict.fromkeys(text(v, '用例编号', 80, True) for v in ids)),
                              'required_checks': list(dict.fromkeys(checks))}
                    conn.execute('INSERT INTO ai_audit_templates(org_id,task_type,version,policy_json,created_by,created_at) VALUES(?,?,?,?,?,?)',
                                 (org, kind, policy['template_version'], json.dumps(policy, ensure_ascii=False), user['id'], now_iso()))
                    write_audit(conn, user, 'ai_audit.template', 'ai_audit_template', kind, '更新团队出口模板', policy, self.client_address[0])
                    return {'template': policy, 'notice': '仅用于后续执行；历史执行保留原出口口径'}
            if path in ('/api/ai-audit/insights', '/api/ai-audit/ab', '/api/ai-audit/experiments') and method == 'GET':
                where, params = ['r.org_id=?'], [org]
                if user['role'] != 'admin':
                    where.append('r.user_id=?'); params.append(user['id'])
                if path.endswith('/insights'):
                    try:
                        days = int(query.get('days', ['7'])[0])
                    except ValueError:
                        raise AppError(400, '时间范围不正确')
                    if days not in (7, 30):
                        raise AppError(400, '支持7天或30天')
                    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days * 2 + 1)).isoformat()[:10]
                    where.append('r.updated_at>=?'); params.append(cutoff)
                elif path.endswith('/ab'):
                    evaluation = text(query.get('evaluation_id', [''])[0], '评测编号', 200, True)
                    where.append("json_extract(r.state_json,'$.evaluation_id')=?"); params.append(evaluation)
                records = conn.execute('SELECT r.*,u.display_name AS member_name FROM ai_audit_runs r JOIN users u ON u.id=r.user_id WHERE ' + ' AND '.join(where) + ' ORDER BY r.id DESC LIMIT 2001', params).fetchall()
                runs = [run_payload(r) for r in records[:2000]]
                if path.endswith('/experiments'):
                    return {'experiments': experiments(runs), 'truncated': len(records) > 2000}
                result = insights(runs, days, query.get('task_type', [''])[0]) if path.endswith('/insights') else ab_compare(runs, evaluation, text(query.get('left', [''])[0], 'A版本', 200, True), text(query.get('right', [''])[0], 'B版本', 200, True))
                if path.endswith('/ab') and query.get('left') == query.get('right'):
                    raise AppError(400, 'A/B须选择不同版本')
                result['truncated'] = len(records) > 2000
                return result
            if path == '/api/ai-audit/health' and method == 'GET':
                sql, params = 'SELECT c.id,c.label,c.last_seen,c.expires_at,c.revoked_at,c.health_json,c.os_username,c.first_ip,c.last_ip,c.ip_source,u.employee_id,u.display_name FROM ai_audit_clients c JOIN users u ON u.id=c.user_id WHERE c.org_id=? AND c.protocol_version=2', [org]
                if user['role'] != 'admin':
                    sql += ' AND c.user_id=?'; params.append(user['id'])
                clients = []
                for row in conn.execute(sql + ' ORDER BY c.id DESC LIMIT 100', params):
                    c = dict(row); c['health'] = json.loads(c.pop('health_json')); clients.append(c)
                return {'clients': clients}
            if path == '/api/ai-audit/compare' and method == 'GET':
                left = self.audit_run(conn, query.get('left', [''])[0], user, org)
                right = self.audit_run(conn, query.get('right', [''])[0], user, org)
                return compare_runs(run_payload(left), run_payload(right))
            if path == '/api/ai-audit/clients':
                if method == 'GET':
                    return {'clients': [dict(r) for r in conn.execute('SELECT id,label,created_at,expires_at,revoked_at,last_seen,os_username,first_ip,last_ip,ip_source FROM ai_audit_clients WHERE protocol_version=2 AND user_id=? AND org_id=? ORDER BY id DESC', (user['id'], org))]}
            parts = path.strip('/').split('/')
            if len(parts) == 4 and parts[:3] == ['api', 'ai-audit', 'clients'] and method == 'DELETE':
                cursor = conn.execute('UPDATE ai_audit_clients SET revoked_at=? WHERE id=? AND user_id=? AND org_id=?', (now_iso(), parts[3], user['id'], org))
                if not cursor.rowcount:
                    raise AppError(404, '凭证不存在')
                write_audit(conn, user, 'ai_audit.client_revoke', 'ai_audit_client', parts[3], '撤销采集凭证', {}, self.client_address[0])
                return {'ok': True}
            if path == '/api/ai-audit/runs' and method == 'GET':
                try:
                    page = max(1, min(100000, int(query.get('page', ['1'])[0])))
                except ValueError:
                    raise AppError(400, '页码不正确')
                where, params = ['r.org_id=?'], [org]
                if user['role'] != 'admin':
                    where.append('r.user_id=?')
                    params.append(user['id'])
                keyword = query.get('q', [''])[0][:100]
                if keyword:
                    where.append('(r.title LIKE ? OR r.task_id LIKE ? OR u.display_name LIKE ?)')
                    params.extend(['%' + keyword + '%'] * 3)
                status = query.get('status', [''])[0]
                if status:
                    where.append('r.status=?')
                    params.append(status)
                sql = ' FROM ai_audit_runs r JOIN users u ON u.id=r.user_id WHERE ' + ' AND '.join(where)
                total = conn.execute('SELECT COUNT(*)' + sql, params).fetchone()[0]
                counts = {r[0]: r[1] for r in conn.execute('SELECT r.status,COUNT(*)' + sql + ' GROUP BY r.status', params)}
                rows = conn.execute('SELECT r.*,u.display_name AS member_name' + sql + ' ORDER BY r.updated_at DESC,r.id DESC LIMIT 30 OFFSET ?', [*params, (page-1)*30]).fetchall()
                return {'runs': [run_payload(r) for r in rows], 'total': total, 'page': page, 'counts': counts}
            if len(parts) >= 4 and parts[:3] == ['api', 'ai-audit', 'runs']:
                row = self.audit_run(conn, parts[3], user, org)
                run = run_payload(row)
                if len(parts) == 4 and method == 'GET':
                    try:
                        before = int(query.get('before', [str(2**53)])[0])
                    except ValueError:
                        raise AppError(400, '事件游标不正确')
                    events = conn.execute('SELECT payload,sequence,source_ip,ip_source FROM ai_audit_events WHERE run_pk=? AND sequence<? ORDER BY sequence DESC LIMIT 51', (row['id'], before)).fetchall()
                    return {'run': run, 'events': [{**json.loads(r['payload']), 'source_ip': r['source_ip'], 'ip_source': r['ip_source']} for r in events[:50]], 'next_before': events[49]['sequence'] if len(events)>50 else None}
                if user['role'] != 'admin':
                    raise AppError(403, '只有管理员可确认出口规则及人工评审')
                if body.get('revision') != run['revision']:
                    raise AppError(409, '候选证据或规则已变化，请刷新后重试')
                if len(parts) == 5 and parts[4] == 'policy' and method == 'PATCH':
                    suite = text(body.get('suite_version'), '测试集版本', 200, True)
                    ids = body.get('case_ids')
                    if not isinstance(ids, list) or not 1 <= len(ids) <= 100:
                        raise AppError(400, '请确认 1 至 100 个必跑用例编号')
                    ids = list(dict.fromkeys(text(v, '用例编号', 80, True) for v in ids))
                    scope = text(body.get('scope'), '修改边界', 2000, True)
                    baseline = text(body.get('baseline'), '基线及目标断言', 2000, True)
                    policy = {'suite_version': suite, 'case_ids': ids, 'scope': scope, 'baseline': baseline, 'confirmed_by': user['id'], 'confirmed_at': now_iso()}
                    run['policy'] = policy
                    run['revision'] += 1
                    conn.execute('UPDATE ai_audit_runs SET policy_json=?,revision=?,status=?,updated_at=? WHERE id=?', (json.dumps(policy, ensure_ascii=False), run['revision'], 'stale' if run['review'] else ('pending' if gate(run['state'], policy) else 'ready'), now_iso(), row['id']))
                    write_audit(conn, user, 'ai_audit.policy', 'ai_audit_run', row['id'], '确认出口规则', policy, self.client_address[0])
                    return {'ok': True}
                if len(parts) == 5 and parts[4] == 'review' and method == 'POST':
                    outcome = body.get('outcome')
                    if outcome not in ('accepted', 'rejected'):
                        raise AppError(400, '评审结论不正确')
                    note = text(body.get('note'), '评审说明', 2000, True)
                    if body.get('candidate_id') != run['state'].get('candidate_id'):
                        raise AppError(409, '候选版本已变化')
                    if outcome == 'accepted':
                        reasons = gate(run['state'], run['policy'])
                        if reasons:
                            raise AppError(409, '不能通过：' + '；'.join(reasons))
                        if body.get('scope_confirmed') is not True or body.get('environment_confirmed') is not True:
                            raise AppError(400, '请核对修改边界、独立验收来源、部署版本和配置')
                    review = {'outcome': outcome, 'note': note, 'candidate_id': run['state'].get('candidate_id'), 'revision': run['revision'], 'reviewer': user['display_name'], 'reviewer_id': user['id'], 'time': now_iso()}
                    conn.execute('UPDATE ai_audit_runs SET review_json=?,status=?,updated_at=? WHERE id=?', (json.dumps(review, ensure_ascii=False), outcome, now_iso(), row['id']))
                    write_audit(conn, user, 'ai_audit.review', 'ai_audit_run', row['id'], '人工验收', review, self.client_address[0])
                    return {'ok': True}
        raise AppError(404, '接口不存在')

    def audit_ingest(self):
        self.audit_require_protocol()
        header = self.headers.get('Authorization', '')
        if not header.startswith('Bearer ') or len(header) > 200:
            raise AppError(401, '缺少采集凭证')
        digest = hashlib.sha256(header[7:].encode()).hexdigest()
        body = self.audit_body()
        events = body.get('events')
        if not isinstance(events, list) or not 1 <= len(events) <= 100:
            raise AppError(400, '每批须包含 1 至 100 个事件')
        events = sorted((validate_event(e) for e in events), key=lambda e: e['local_sequence'])
        with connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            client = conn.execute('SELECT * FROM ai_audit_clients WHERE token_hash=? AND revoked_at IS NULL AND expires_at>?', (digest, now_iso())).fetchone()
            if not client or client['protocol_version'] != 2:
                raise AppError(401, '设备登记已失效、被撤销或协议不支持')
            user = conn.execute('SELECT * FROM users WHERE id=? AND active=1', (client['user_id'],)).fetchone()
            if not user or user['user_type'] == 'guest' or user['org_unit_id'] != client['org_id']:
                raise AppError(403, '成员已停用或组织已变更，请重新登记设备')
            if account_name(user['employee_id'] or '') != client['os_username']:
                raise AppError(403, '系统工号已变化，请重新登记设备')
            accepted = []
            for event in events:
                if event['member_id'] != str(user['id']):
                    raise AppError(403, '上报成员与凭证不匹配')
                payload = json.dumps(event, ensure_ascii=False, sort_keys=True)
                prior = conn.execute('SELECT payload FROM ai_audit_events WHERE client_id=? AND event_id=?', (client['id'], event['event_id'])).fetchone()
                if prior:
                    if prior['payload'] != payload:
                        raise AppError(409, '同一事件编号不能覆盖历史记录')
                    accepted.append(event['event_id'])
                    continue
                collision = conn.execute('SELECT 1 FROM ai_audit_events WHERE client_id=? AND sequence=?', (client['id'], event['local_sequence'])).fetchone()
                if collision:
                    raise AppError(409, '客户端序号冲突，请为另一工作目录使用独立凭证')
                row = conn.execute('SELECT * FROM ai_audit_runs WHERE client_id=? AND run_id=?', (client['id'], event['run_id'])).fetchone()
                if row and (row['task_id'] != event['task_id'] or row['source_client'] != event['client_id']):
                    raise AppError(409, '运行身份不可更改')
                if not row:
                    key = conn.execute('INSERT INTO ai_audit_runs(run_id,task_id,client_id,user_id,org_id,source_client,title,stage,status,updated_at,state_json) VALUES(?,?,?,?,?,?,?,\'analysis\',\'pending\',?,\'{}\')', (event['run_id'], event['task_id'], client['id'], user['id'], client['org_id'], event['client_id'], event['task_id'], now_iso())).lastrowid
                    row = conn.execute('SELECT * FROM ai_audit_runs WHERE id=?', (key,)).fetchone()
                state = json.loads(row['state_json'])
                if event['type'] == 'task.started' and 'task.started' in state.get('sequences', {}):
                    for field in FIELDS['task.started']:
                        if field == 'stage':
                            continue
                        default = 'software' if field == 'task_type' else ''
                        if state.get(field, default) != event['data'].get(field, default):
                            raise AppError(409, '同一次执行的任务类型和对照条件不可改写，请新建执行')
                old_candidate = state.get('candidate_id')
                old_snapshot = state.get('snapshot', {})
                if event['type'] == 'cpd.workflow.snapshot':
                    previous = state.get('cpd')
                    if previous and any(previous.get(k) != event['data'].get(k) for k in ('profile_id', 'workflow_id')):
                        raise AppError(409, 'CPD 工作流归属不可更改')
                changed = project(state, event)
                if event['type'] == 'candidate.snapshot' and old_candidate == state.get('candidate_id') and all(old_snapshot.get(k) == state.get('snapshot', {}).get(k) for k in ('rules', 'skills')):
                    changed = False
                revision = row['revision'] + int(changed)
                policy = json.loads(row['policy_json'])
                if not policy or (event['type'] == 'task.started' and 'task.started' not in json.loads(row['state_json']).get('sequences', {}) and policy.get('source') == 'template'):
                    policy = self.audit_template(conn, client['org_id'], state.get('task_type', 'software'))
                review = json.loads(row['review_json'] or 'null')
                status = (review['outcome'] if review['revision'] == revision else 'stale') if review else ('pending' if gate(state, policy) else 'ready')
                conn.execute('INSERT INTO ai_audit_events(client_id,event_id,run_pk,sequence,payload,received_at,source_ip,ip_source) VALUES(?,?,?,?,?,?,?,?)', (client['id'], event['event_id'], row['id'], event['local_sequence'], payload, now_iso(), *self.audit_source_ip()))
                conn.execute('UPDATE ai_audit_runs SET state_json=?,title=?,stage=?,status=?,revision=?,updated_at=?,policy_json=? WHERE id=?', (json.dumps(state, ensure_ascii=False), state.get('title', row['task_id']), state.get('stage', 'analysis'), status, revision, now_iso(), json.dumps(policy, ensure_ascii=False), row['id']))
                accepted.append(event['event_id'])
            conn.execute('UPDATE ai_audit_clients SET last_seen=?,last_ip=?,ip_source=? WHERE id=?', (now_iso(), *self.audit_source_ip(), client['id']))
        return {'accepted_ids': accepted}

    def audit_template(self, conn, org, kind):
        row = conn.execute('SELECT policy_json FROM ai_audit_templates WHERE org_id=? AND task_type=? ORDER BY version DESC LIMIT 1', (org, kind)).fetchone()
        return json.loads(row['policy_json']) if row else default_policy(kind)

    def audit_heartbeat(self):
        self.audit_require_protocol()
        header = self.headers.get('Authorization', '')
        if not header.startswith('Bearer ') or len(header) > 200:
            raise AppError(401, '缺少采集凭证')
        body = self.audit_body()
        pending = body.get('pending', 0)
        if type(pending) is not int or not 0 <= pending <= 1000000:
            raise AppError(400, '待传数量不正确')
        health = {'pending': pending, 'version': text(body.get('version', ''), '插件版本', 40),
                  'last_error': text(body.get('last_error', ''), '连接错误', 120), 'received_at': now_iso()}
        with connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            client = conn.execute('SELECT * FROM ai_audit_clients WHERE token_hash=? AND revoked_at IS NULL AND expires_at>?',
                                  (hashlib.sha256(header[7:].encode()).hexdigest(), now_iso())).fetchone()
            if not client or client['protocol_version'] != 2:
                raise AppError(401, '设备登记已失效、被撤销或协议不支持')
            user = conn.execute('SELECT * FROM users WHERE id=? AND active=1', (client['user_id'],)).fetchone()
            if not user or user['user_type'] == 'guest' or user['org_unit_id'] != client['org_id']:
                raise AppError(403, '成员或组织已变化')
            if account_name(user['employee_id'] or '') != client['os_username']:
                raise AppError(403, '系统工号已变化，请重新登记设备')
            conn.execute('UPDATE ai_audit_clients SET last_seen=?,health_json=?,last_ip=?,ip_source=? WHERE id=?', (now_iso(), json.dumps(health, ensure_ascii=False), *self.audit_source_ip(), client['id']))
            return {'ok': True, 'member_id': str(user['id'])}

    def audit_source_ip(self):
        source = self.client_address[0]
        peer = getattr(self, '_direct_peer_ip', source)
        return source, 'trusted_proxy' if source != peer else 'peer'

    def audit_require_protocol(self):
        if self.headers.get('X-Team-Audit-Protocol') != '2':
            raise AppError(426, '请使用当前工号采集插件，旧接入协议不再支持')

    def audit_enroll(self):
        self.audit_require_protocol()
        body = self.audit_body()
        employee = account_name(body.get('employee_id'))
        device = text(body.get('device_id'), '设备编号', 128, True)
        proof = body.get('device_token')
        if not isinstance(proof, str) or not re.fullmatch(r'[a-f0-9]{64}', proof):
            raise AppError(400, '设备登记格式不正确')
        label = text(body.get('label', 'DSH'), '设备名称', 80, True)
        digest = hashlib.sha256(proof.encode()).hexdigest()
        source, source_kind = self.audit_source_ip()
        with connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            users = conn.execute('SELECT * FROM users WHERE lower(employee_id)=?', (employee,)).fetchall()
            if len(users) != 1 or not users[0]['active'] or users[0]['user_type'] == 'guest' or not users[0]['org_unit_id']:
                raise AppError(403, '系统工号未匹配到唯一有效成员')
            user = dict(users[0])
            existing = conn.execute('SELECT user_id,org_id,protocol_version FROM ai_audit_clients WHERE token_hash=?', (digest,)).fetchone()
            if existing and (existing['protocol_version'] != 2 or existing['user_id'] != user['id'] or existing['org_id'] != user['org_unit_id']):
                raise AppError(403, '设备所属账号或团队已变化，请联系管理员')
            prior = conn.execute('SELECT * FROM ai_audit_clients WHERE user_id=? AND org_id=? AND device_key=?', (user['id'], user['org_unit_id'], device)).fetchone()
            if prior and (prior['protocol_version'] != 2 or prior['revoked_at'] or not secrets.compare_digest(prior['token_hash'], digest)):
                raise AppError(403, '设备已撤销或登记信息不匹配，请联系管理员')
            expires = (dt.datetime.now() + dt.timedelta(days=90)).replace(microsecond=0).isoformat()
            if not prior:
                key = conn.execute('INSERT INTO ai_audit_clients(label,user_id,org_id,token_hash,created_at,expires_at,os_username,device_key,protocol_version,first_ip,last_ip,ip_source,last_seen) VALUES(?,?,?,?,?,?,?,?,2,?,?,?,?)',
                                   (label, user['id'], user['org_unit_id'], digest, now_iso(), expires, employee, device, source, source, source_kind, now_iso())).lastrowid
                write_audit(conn, user, 'ai_audit.employee_enroll', 'ai_audit_client', key, '系统工号关联设备', {'employee_id': employee, 'source_ip': source, 'ip_source': source_kind}, source)
            else:
                key = prior['id']
                conn.execute('UPDATE ai_audit_clients SET expires_at=?,last_ip=?,ip_source=?,last_seen=? WHERE id=?', (expires, source, source_kind, now_iso(), key))
            return {'ok': True, 'id': key, 'member_id': str(user['id']), 'org_id': user['org_unit_id'], 'employee_id': employee, 'expires_at': expires, 'source_ip': source, 'ip_source': source_kind}
