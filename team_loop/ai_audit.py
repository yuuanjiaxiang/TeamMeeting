"""Client telemetry projection and conservative acceptance gates; no SSO dependencies."""
import datetime as dt
import json
import re

from .common import AppError

STAGES = ('analysis', 'development', 'build', 'deploy', 'validation', 'review', 'blocked', 'done')
FIELDS = {
    'cpd.workflow.snapshot': ('source', 'profile_id', 'workflow_id', 'baseline_commit', 'tested_candidate', 'delivery_commit', 'stages'),
    'task.started': ('title', 'evaluation_id', 'case_id', 'variant', 'rules_version', 'skills_version', 'stage', 'baseline_commit', 'environment_id', 'model_version', 'dataset_split', 'task_type'),
    'task.progress': ('stage', 'blocker', 'next_step'),
    'candidate.snapshot': ('commit_sha', 'candidate_id', 'complete', 'reason', 'rules', 'skills'),
    'tool.completed': ('tool_name', 'call_id', 'is_error', 'error_code'),
    'agent.status': ('status',),
    'request.completed': ('turn', 'step', 'interrupted', 'inputTokens', 'outputTokens', 'totalTokens', 'session_seq'),
    'request.failed': ('turn', 'step', 'interrupted', 'session_seq'),
    'check.completed': ('kind', 'exit_code', 'signal', 'duration_ms', 'candidate_id', 'after_candidate_id', 'unchanged', 'result', 'report', 'report_error', 'note'),
}


def init_schema(conn):
    statements = (
        """CREATE TABLE IF NOT EXISTS ai_audit_clients (
            id INTEGER PRIMARY KEY, label TEXT NOT NULL, user_id INTEGER NOT NULL REFERENCES users(id),
            org_id INTEGER NOT NULL REFERENCES org_units(id), token_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT, last_seen TEXT)""",
        """CREATE TABLE IF NOT EXISTS ai_audit_runs (
            id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, task_id TEXT NOT NULL,
            client_id INTEGER NOT NULL REFERENCES ai_audit_clients(id), user_id INTEGER NOT NULL REFERENCES users(id),
            org_id INTEGER NOT NULL REFERENCES org_units(id), source_client TEXT NOT NULL,
            title TEXT NOT NULL, stage TEXT NOT NULL, status TEXT NOT NULL, updated_at TEXT NOT NULL,
            state_json TEXT NOT NULL, policy_json TEXT NOT NULL DEFAULT '{}', review_json TEXT,
            revision INTEGER NOT NULL DEFAULT 0, UNIQUE(client_id,run_id))""",
        """CREATE TABLE IF NOT EXISTS ai_audit_events (
            id INTEGER PRIMARY KEY, client_id INTEGER NOT NULL, event_id TEXT NOT NULL,
            run_pk INTEGER NOT NULL REFERENCES ai_audit_runs(id), sequence INTEGER NOT NULL,
            payload TEXT NOT NULL, received_at TEXT NOT NULL, UNIQUE(client_id,event_id), UNIQUE(client_id,sequence))""",
        'CREATE INDEX IF NOT EXISTS ai_audit_run_scope ON ai_audit_runs(org_id,user_id,updated_at DESC)',
        'CREATE INDEX IF NOT EXISTS ai_audit_event_run ON ai_audit_events(run_pk,sequence DESC)',
    )
    for sql in statements:
        conn.execute(sql)
    from .database import ensure_column
    ensure_column(conn, 'ai_audit_clients', 'health_json', "TEXT NOT NULL DEFAULT '{}'")
    ensure_column(conn, 'ai_audit_clients', 'os_username', 'TEXT')
    ensure_column(conn, 'ai_audit_clients', 'device_key', 'TEXT')
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS ai_audit_device ON ai_audit_clients(user_id,org_id,device_key) WHERE device_key IS NOT NULL')
    for column in ('first_ip', 'last_ip', 'ip_source'):
        ensure_column(conn, 'ai_audit_clients', column, "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, 'ai_audit_clients', 'protocol_version', 'INTEGER NOT NULL DEFAULT 1')
    ensure_column(conn, 'ai_audit_events', 'source_ip', "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, 'ai_audit_events', 'ip_source', "TEXT NOT NULL DEFAULT ''")
    conn.execute('''CREATE TABLE IF NOT EXISTS ai_audit_templates (
        id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES org_units(id),
        task_type TEXT NOT NULL, version INTEGER NOT NULL, policy_json TEXT NOT NULL,
        created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL,
        UNIQUE(org_id,task_type,version))''')
    # New access is opt-in for existing/custom user types; administrators bypass module ACLs.
    conn.execute("""INSERT OR IGNORE INTO module_permissions
        (user_type_key,module_key,can_view,can_create,can_edit,can_delete,updated_at)
        SELECT key,'ai-audit',0,0,0,0,datetime('now') FROM user_types""")


def text(value, name, limit=200, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()) or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', value):
        raise AppError(400, f'{name} 格式不正确')
    return value


def validate_event(event):
    if not isinstance(event, dict) or event.get('schema_version') != 1 or event.get('type') not in FIELDS:
        raise AppError(400, '不支持的事件类型或协议版本')
    for key in ('event_id', 'client_id', 'member_id', 'task_id', 'run_id'):
        text(event.get(key), key, 128, True)
    seq = event.get('local_sequence')
    if type(seq) is not int or not 0 < seq < 2**53:
        raise AppError(400, '事件序号必须为正整数')
    try:
        stamp = dt.datetime.fromisoformat(event['time'].replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            raise ValueError()
    except (KeyError, ValueError, TypeError, AttributeError):
        raise AppError(400, '事件时间须包含时区')
    if event.get('evidence') not in ('observed', 'tool', 'self_report'):
        raise AppError(400, '客户端不能提交人工验收结论')
    data = event.get('data')
    if not isinstance(data, dict) or len(json.dumps(data)) > 24000:
        raise AppError(400, '事件数据过大或格式不正确')
    # Drop unrecognized fields (prompts, commands and raw output are not collected).
    data = {k: v for k, v in data.items() if k in FIELDS[event['type']]}
    if event['type'] == 'cpd.workflow.snapshot':
        if event['evidence'] != 'observed':
            raise AppError(400, 'CPD 本地结果必须标记为文件观察来源')
        from .ai_audit_cpd import validate_snapshot
        data = validate_snapshot(data)
    if event['type'] == 'task.started':
        text(data.get('title'), 'title', 200, True)
        for key in ('evaluation_id', 'case_id', 'variant', 'rules_version', 'skills_version', 'baseline_commit', 'environment_id', 'model_version', 'dataset_split'):
            text(data.get(key, ''), key)
        if data.get('task_type', 'software') not in ('software', 'document', 'diagnosis'):
            raise AppError(400, '未知任务类型')
    if event['type'] == 'task.progress':
        if data.get('stage') not in STAGES:
            raise AppError(400, '未知任务阶段')
        for key in ('blocker', 'next_step'):
            text(data.get(key, ''), key, 500)
    if event['type'] == 'candidate.snapshot' and data.get('complete') is True:
        if not re.fullmatch('[a-f0-9]{64}', str(data.get('candidate_id', ''))):
            raise AppError(400, '候选快照哈希不正确')
    if event['type'] == 'check.completed':
        if event['evidence'] != 'tool' or data.get('kind') not in ('build', 'deploy', 'test'):
            raise AppError(400, '验证事件必须来自工具且具有合法类别')
        if data.get('report') is not None:
            report = data['report']
            if not isinstance(report, dict):
                raise AppError(400, '测试报告格式不正确')
            text(report.get('suite_version'), 'suite_version', 200, True)
            for key in ('passed', 'failed', 'not_run', 'skipped'):
                if type(report.get(key)) is not int or not 0 <= report[key] <= 1000000:
                    raise AppError(400, '测试数量不正确')
            if 'cases' in report:
                cases = report['cases']
                if not isinstance(cases, list) or len(cases) > 500:
                    raise AppError(400, '用例数量不正确')
                seen = set()
                cleaned = []
                for case in cases:
                    if not isinstance(case, dict):
                        raise AppError(400, '用例格式不正确')
                    key = text(case.get('id'), '用例编号', 80, True)
                    if key in seen or case.get('status') not in ('passed', 'failed', 'not_run', 'skipped'):
                        raise AppError(400, '用例编号重复或状态不正确')
                    seen.add(key)
                    cleaned.append({'id': key, 'status': case['status'], 'expected': text(case.get('expected'), '预期断言', 1000), 'actual': text(case.get('actual'), '实际输出', 1000)})
                if any(sum(c['status'] == k for c in cleaned) != report[k] for k in ('passed', 'failed', 'not_run', 'skipped')):
                    raise AppError(400, '用例明细与汇总数量不一致')
                report = {**{k: report[k] for k in ('suite_version', 'passed', 'failed', 'not_run', 'skipped')}, 'cases': cleaned}
            else:
                report = {k: report[k] for k in ('suite_version', 'passed', 'failed', 'not_run', 'skipped')}
            data['report'] = report
    return {**{k: event[k] for k in ('schema_version', 'event_id', 'client_id', 'member_id', 'task_id', 'run_id', 'time', 'local_sequence', 'type', 'evidence')}, 'data': data}


def project(state, event):
    """Per-field sequence guards handle retry batches arriving in any order."""
    kind, seq, data = event['type'], event['local_sequence'], event['data']
    # Ingest deduplicates immutable events before projection; include late older checks in statistics.
    state['first_event'] = min(state.get('first_event', event['time']), event['time'])
    if kind == 'check.completed':
        stats = state.setdefault('attempt_stats', {}).setdefault(data['kind'], {'count': 0, 'duration_ms': 0})
        stats['count'] += 1
        duration = data.get('duration_ms')
        if type(duration) in (int, float) and 0 <= duration <= 7 * 86400000:
            stats['duration_ms'] += duration
        if seq < stats.get('first_sequence', 2**53):
            stats.update(first_sequence=seq, first=data, first_snapshot_verified=bool(state.get('snapshot', {}).get('complete') and state.get('candidate_id') == data.get('candidate_id') and state.get('sequences', {}).get('candidate.snapshot', 2**53) < seq))
    if kind == 'candidate.snapshot' and data.get('complete') is True:
        for stats in state.get('attempt_stats', {}).values():
            if stats.get('first', {}).get('candidate_id') == data.get('candidate_id') and seq < stats.get('first_sequence', 0):
                stats['first_snapshot_verified'] = True
    if kind == 'candidate.snapshot' and seq < state.get('first_snapshot_sequence', 2**53):
        state['first_snapshot_sequence'], state['first_snapshot'] = seq, data
    versions = state.setdefault('sequences', {})
    slot = kind + (':' + data['kind'] if kind == 'check.completed' else '')
    if seq <= versions.get(slot, 0):
        return False
    versions[slot] = seq
    if kind == 'task.started':
        state.update({k: v for k, v in data.items() if k != 'stage'})
        state['started_at'] = event['time']
        if state.get('stage_sequence', 0) < seq:
            state['stage'], state['stage_sequence'] = 'analysis', seq
    elif kind == 'task.progress':
        state.update({k: v for k, v in data.items() if k != 'stage'})
        if state.get('stage_sequence', 0) < seq:
            state['stage'], state['stage_sequence'] = data['stage'], seq
    elif kind == 'cpd.workflow.snapshot':
        state['cpd'] = data
        if state.get('stage_sequence', 0) < seq:
            active = next((n for n in data['stages'] if n['status'] != 'done'), data['stages'][-1])
            state['stage'] = 'blocked' if active['status'] in ('failed', 'question') else {'word': 'analysis', 'develop': 'development', 'release': 'validation'}[active['name']]
            state['stage_sequence'] = seq
    elif kind == 'candidate.snapshot':
        previous = state.get('snapshot')
        if previous is not None and any(previous.get(k, []) != data.get(k, []) for k in ('rules', 'skills')):
            state['capability_sequence'] = seq
        state['snapshot'] = data
        state['candidate_id'] = data.get('candidate_id') if data.get('complete') is True else None
    elif kind == 'check.completed':
        state.setdefault('checks', {})[data['kind']] = data
        state.setdefault('check_times', {})[data['kind']] = event['time']
        if state.get('stage_sequence', 0) < seq:
            state['stage'], state['stage_sequence'] = {'build': 'build', 'deploy': 'deploy', 'test': 'validation'}[data['kind']], seq
    state['last_event'] = event['time'] if seq >= state.get('last_sequence', 0) else state.get('last_event')
    state['last_sequence'] = max(seq, state.get('last_sequence', 0))
    return kind in ('task.started', 'candidate.snapshot', 'check.completed', 'cpd.workflow.snapshot')


def gate(state, policy):
    reasons = []
    candidate = state.get('candidate_id')
    if not candidate:
        reasons.append('缺少完整候选代码快照')
    if not policy.get('suite_version') or not policy.get('case_ids'):
        reasons.append('尚未配置出口模板的测试集版本与必跑用例')
    for kind, label in (('build', '编译'), ('deploy', '部署'), ('test', '验证')):
        if kind not in policy.get('required_checks', ['build', 'deploy', 'test']):
            continue
        c = state.get('checks', {}).get(kind, {})
        if state.get('sequences', {}).get('check.completed:' + kind, 0) < state.get('capability_sequence', 0):
            reasons.append(f'{label}早于规则或Skills变更，需重新验证')
            continue
        if not candidate or c.get('candidate_id') != candidate or c.get('after_candidate_id') != candidate or c.get('unchanged') is not True:
            reasons.append(f'{label}证据缺失、过期或执行中代码变化')
            continue
        if type(c.get('exit_code')) is not int or c['exit_code'] != 0:
            reasons.append(f'{label}命令未成功')
        if kind == 'test':
            report = c.get('report') or {}
            if report.get('suite_version') != policy.get('suite_version'):
                reasons.append('测试集版本不符')
            if not report.get('passed') or any(report.get(k, 1) != 0 for k in ('failed', 'not_run', 'skipped')):
                reasons.append('测试存在失败、未执行、跳过或缺少报告')
            cases = report.get('cases')
            if not isinstance(cases, list) or len(cases) > 500:
                reasons.append('缺少逐用例断言与实际输出')
            else:
                valid = {c['id'] for c in cases if isinstance(c, dict) and isinstance(c.get('id'), str)
                         and c.get('status') == 'passed' and isinstance(c.get('actual'), str) and c['actual'].strip()
                         and isinstance(c.get('expected'), str) and c['expected'].strip()}
                if not set(policy.get('case_ids', [])) <= valid:
                    reasons.append('必跑用例未全部提供通过断言与实际输出')
    return list(dict.fromkeys(reasons))


def current_check(state, kind):
    check = state.get('checks', {}).get(kind, {})
    candidate = state.get('candidate_id')
    return bool(candidate and check.get('candidate_id') == candidate
                and check.get('after_candidate_id') == candidate and check.get('unchanged') is True
                and state.get('sequences', {}).get('check.completed:' + kind, 0) >= state.get('capability_sequence', 0))


def exit_outcome(state, policy):
    """Unknown is not failure; only current, complete required evidence enters rates."""
    if not policy.get('suite_version') or not policy.get('case_ids'):
        return 'unverified'
    checks = state.get('checks', {})
    required = policy.get('required_checks', ['build', 'deploy', 'test'])
    if not all(current_check(state, k) and type(checks[k].get('exit_code')) is int for k in required):
        return 'unverified'
    # A recorded command failure is evidence of failure, even without a test report.
    if any(checks[k]['exit_code'] != 0 for k in required):
        return 'failed'
    report = checks.get('test', {}).get('report') or {}
    cases = report.get('cases')
    if report.get('suite_version') != policy['suite_version'] or not isinstance(cases, list):
        return 'unverified'
    case_map = {c['id']: c for c in cases}
    if not set(policy['case_ids']) <= case_map.keys():
        return 'unverified'
    if any(report.get(k, 1) != 0 for k in ('not_run', 'skipped')):
        return 'unverified'
    if any(c.get('status') not in ('passed', 'failed') or not c.get('expected', '').strip()
           or not c.get('actual', '').strip() for c in cases):
        return 'unverified'
    return 'passed' if not gate(state, policy) else 'failed'


def run_payload(row):
    result = dict(row)
    state = json.loads(result.pop('state_json'))
    policy = json.loads(result.pop('policy_json'))
    review = json.loads(result.pop('review_json') or 'null')
    reasons = gate(state, policy)
    if state.get('cpd'):
        from .ai_audit_cpd import result as cpd_result
        result['cpd_result'] = cpd_result(state['cpd'])
    if review and review.get('revision') == result['revision']:
        status = review['outcome']
    elif review:
        status = 'stale'
    elif reasons:
        status = 'pending'
    else:
        status = 'ready'
    return {**result, 'state': state, 'policy': policy, 'review': review, 'status': status,
            'exit_status': 'passed' if not reasons else 'incomplete', 'exit_outcome': exit_outcome(state, policy),
            'gate_reasons': reasons}


def compare_runs(left, right):
    """Compare declared controls; this is not a causal capability-improvement claim."""
    controls = ('evaluation_id', 'case_id', 'baseline_commit', 'environment_id', 'model_version', 'dataset_split')
    mismatches = [key for key in controls if not left['state'].get(key) or left['state'].get(key) != right['state'].get(key)]
    for key in ('suite_version', 'case_ids'):
        if not left['policy'].get(key) or left['policy'].get(key) != right['policy'].get(key):
            mismatches.append(key)
    if left['id'] == right['id']:
        mismatches.append('same_run')
    comparable = not mismatches
    conclusion = '条件缺失或不一致，不作提升判断'
    if comparable:
        if left['status'] == 'accepted' and right['status'] == 'rejected':
            conclusion = '旧版已验收，新版被退回，需核对退化原因'
        elif left['status'] == 'rejected' and right['status'] == 'accepted':
            conclusion = '该问题新版验收结果改善，尚不代表整体能力提升'
        elif left['status'] == right['status'] == 'accepted':
            conclusion = '两次执行均已验收；仍需保留集和重复验证'
        else:
            conclusion = '对照条件声明一致，尚无完整人工验收对照'
    return {'left': left, 'right': right, 'comparable': comparable, 'mismatches': mismatches, 'conclusion': conclusion}
