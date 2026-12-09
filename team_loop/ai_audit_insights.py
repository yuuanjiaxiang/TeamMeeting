"""Bounded, scoped evidence summaries. Suggestions are reproducible rules, not model diagnoses."""
import datetime as dt
import json
from collections import defaultdict
from statistics import median

from .ai_audit import gate, current_check, exit_outcome
from .ai_audit_proposals import proposal
from .ai_audit_cpd import summary as cpd_summary

TASK_TYPES = {'software': '软件开发', 'document': '文档修改', 'diagnosis': '问题定位'}


def default_policy(task_type='software'):
    return {'task_type': task_type, 'required_checks': ['build', 'test'] if task_type == 'software' else ['test'],
            'suite_version': '', 'case_ids': [], 'template_version': 0, 'source': 'template'}


def metrics(run):
    s, p = run['state'], run['policy']
    stats = s.get('attempt_stats', {})
    required = p.get('required_checks', ['build', 'deploy', 'test'])
    outcome = exit_outcome(s, p)
    evaluated, passed = outcome != 'unverified', outcome == 'passed'
    first = {k: v['first'] for k, v in stats.items() if 'first' in v}
    first_verified = all(stats.get(k, {}).get('first_snapshot_verified') for k in required)
    first_pass = None if not evaluated or not first_verified else not gate({'candidate_id': first.get('test', {}).get('candidate_id'), 'checks': first}, p)
    durations = [v.get('duration_ms', 0) for v in stats.values()]
    exit_ms = None
    if passed and s.get('started_at') and all(k in s.get('check_times', {}) for k in required):
        try:
            end = max(dt.datetime.fromisoformat(s['check_times'][k].replace('Z', '+00:00')) for k in required)
            start = dt.datetime.fromisoformat(s['started_at'].replace('Z', '+00:00'))
            value = (end - start).total_seconds() * 1000
            exit_ms = value if 0 <= value <= 90 * 86400000 else None
        except (TypeError, ValueError):
            pass
    return {'exit_ms': exit_ms, 'evaluated': evaluated, 'passed': passed, 'first_pass': first_pass,
            'attempts': stats.get('test', {}).get('count', 0), 'validation_ms': sum(durations),
            'task_type': s.get('task_type', p.get('task_type', 'software'))}


def summarize(runs):
    values = [metrics(r) for r in runs]
    tested = [m for m in values if m['evaluated']]
    first = [m for m in tested if m['first_pass'] is not None]
    times = [m['validation_ms'] for m in tested if m['validation_ms'] > 0]
    exits = [m['exit_ms'] for m in values if m['exit_ms'] is not None]
    return {'median_exit_ms': median(exits) if exits else None, 'runs': len(runs), 'evaluated': len(tested), 'unverified': len(values) - len(tested),
            'failed': sum(not m['passed'] for m in tested),
            'coverage_rate': round(100 * len(tested) / len(values), 1) if values else None,
            'passed': sum(m['passed'] for m in values),
            'pass_rate': round(100 * sum(m['passed'] for m in tested) / len(tested), 1) if tested else None,
            'first_pass_rate': round(100 * sum(m['first_pass'] for m in first) / len(first), 1) if first else None,
            'median_validation_ms': median(times) if times else None,
            'median_retries': median(max(0, m['attempts'] - 1) for m in tested) if tested else None}


def insights(runs, days=7, task_type='', now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.date()
    current_start = today - dt.timedelta(days=days - 1)
    previous_start = current_start - dt.timedelta(days=days)
    current, previous, buckets, reasons = [], [], defaultdict(list), defaultdict(list)
    for r in runs:
        m = metrics(r)
        if task_type and m['task_type'] != task_type:
            continue
        try:
            day = dt.datetime.fromisoformat(r['state'].get('started_at', r['state'].get('first_event', r['updated_at'])).replace('Z', '+00:00')).astimezone(dt.timezone.utc).date()
        except (ValueError, TypeError):
            continue
        if previous_start <= day <= today:
            buckets[day.isoformat()].append(r)
        if previous_start <= day < current_start:
            previous.append(r)
        if not current_start <= day <= today:
            continue
        current.append(r)
        if r['state'].get('cpd') and not r['state'].get('checks'):
            reasons['cpd_report_missing'].append(r)
            for node in r['state']['cpd']['stages']:
                if node['status'] == 'failed':
                    reasons['cpd_failed_' + node['name']].append(r)
            continue
        for kind in r['policy'].get('required_checks', ['build', 'deploy', 'test']):
            if not current_check(r['state'], kind):
                reasons['evidence_missing'].append(r)
        for kind, check in r['state'].get('checks', {}).items():
            if not current_check(r['state'], kind):
                continue
            if type(check.get('exit_code')) is int and check['exit_code'] != 0:
                reasons[kind + '_failed'].append(r)
            report = check.get('report') or {}
            if check.get('report_error') or (kind == 'test' and check.get('exit_code') == 0 and not m['evaluated']):
                reasons['report_missing'].append(r)
            if report.get('suite_version') != r['policy'].get('suite_version'):
                continue
            for case in report.get('cases', []):
                if case.get('status') in ('failed', 'not_run', 'skipped'):
                    reasons['case:' + case['id']].append(r)
        if not r['state'].get('candidate_id'):
            reasons['snapshot_missing'].append(r)
        if not r['policy'].get('suite_version') or not r['policy'].get('case_ids'):
            reasons['policy_missing'].append(r)
    suggestions = {
        'cpd_report_missing': ('CPD 本地结果缺少逐用例报告', '先由现有 IT 工具导出测试集版本、用例预期/实际和结果，再适配采集；不要从平台节点完成推断出口通过。'),
        'cpd_failed_word': ('CPD 文档节点失败', '在本地平台检查 Word 转换、图像分类与人工澄清记录；当前采集不上传正文或错误原文。'),
        'cpd_failed_develop': ('CPD 开发节点失败', '在本地平台核对已确认需求、仓库基线和开发节点执行记录，不将节点失败直接等同为测试用例失败。'),
        'cpd_failed_release': ('CPD 出包部署节点失败', '在本地平台检查出包、部署、IT 的 pipeline.log 及候选变化，明确实际失败环节后再修复。'),
        'build_failed': ('编译失败集中出现', '开发流程增加依赖、配置和编译目标检查；修改后先运行最小编译。'),
        'deploy_failed': ('部署命令失败', '部署前检查目标连接、权限与版本配置，将环境问题单独分类。'),
        'test_failed': ('验证命令失败', '修复前复现目标问题，修改后运行目标用例及关联回归。'),
        'report_missing': ('缺少有效验证报告', '为验证命令配置报告适配，使用每次唯一的报告路径。'),
        'snapshot_missing': ('缺少候选快照', '在验证前后生成完整快照，检查工程根目录和忽略规则。'),
        'policy_missing': ('出口模板尚未配置', '按任务类型一次配置测试集及必跑用例，无需逐任务审核。'),
        'evidence_missing': ('当前版本的验证证据不齐', '先检查采集、候选版本及报告关联；不要把缺证直接归因为开发能力问题。'),
    }
    improvements = []
    for key, values in sorted(reasons.items(), key=lambda x: -len({r['id'] for r in x[1]}))[:8]:
        title, step = suggestions.get(key, ('用例 ' + key.removeprefix('case:') + ' 未达到出口', '将该失败用例纳入修复前复现与修改后回归，检查前置条件与预期断言。'))
        improvements.append(proposal(key, title, step, values))
    a, b = summarize(current), summarize(previous)
    delta = round(a['pass_rate'] - b['pass_rate'], 1) if a['pass_rate'] is not None and b['pass_rate'] is not None else None
    direction = 'insufficient' if min(a['evaluated'], b['evaluated']) < 10 else 'up' if delta > 0 else 'down' if delta < 0 else 'flat'
    # Compare measurement controls, not reviewer metadata or template save times.
    controls = lambda records: {json.dumps([r['state'].get(k, '') for k in ('task_type', 'model_version', 'environment_id')] + [r['policy'].get(k) for k in ('suite_version', 'case_ids', 'required_checks')], sort_keys=True) for r in records}
    return {'cpd': cpd_summary(current), 'current': a, 'previous': b, 'delta_pp': delta, 'direction': direction, 'days': days,
            'scope_changed': bool(current and previous and controls(current) != controls(previous)),
            'previous_series': [{'day': (previous_start + dt.timedelta(days=i)).isoformat(), **summarize(buckets[(previous_start + dt.timedelta(days=i)).isoformat()])} for i in range(days)],
            'series': [{'day': (current_start + dt.timedelta(days=i)).isoformat(), **summarize(buckets[(current_start + dt.timedelta(days=i)).isoformat()])} for i in range(days)],
            'improvements': improvements, 'notice': '按执行开始日（UTC）分组；方向仅为观察变化，不代表因果提升。少于10次有效验证不判方向；未知证据不算失败。达出口历时使用客户端时间，包含等待；命令耗时为编译、部署、验证累计耗时。'}


def ab_compare(runs, evaluation, left, right):
    controls = ('case_id', 'baseline_commit', 'environment_id', 'model_version', 'dataset_split')
    groups, excluded = defaultdict(lambda: {'left': [], 'right': []}), []
    for r in runs:
        s, p = r['state'], r['policy']
        if s.get('evaluation_id') != evaluation or s.get('variant') not in (left, right):
            continue
        missing = [k for k in controls if not s.get(k)]
        missing += [k for k in ('suite_version', 'case_ids') if not p.get(k)]
        if not (s.get('rules_version') or s.get('skills_version')):
            missing.append('rules/skills version')
        if missing:
            excluded.append({'id': r['id'], 'reason': ', '.join(missing)}); continue
        key = tuple(s[k] for k in controls) + (p['suite_version'], tuple(sorted(p['case_ids'])),
              tuple(sorted(p.get('required_checks', ['build', 'deploy', 'test']))), s.get('task_type', 'software'))
        groups[key]['left' if s['variant'] == left else 'right'].append(r)
    matched_left, matched_right, cases = [], [], []
    for key, sides in groups.items():
        # Equal repetitions per fixed control group; unmatched extra runs are visible and excluded.
        l, r = sorted(sides['left'], key=lambda x: x['id']), sorted(sides['right'], key=lambda x: x['id'])
        n = min(len(l), len(r))
        for run in l[n:] + r[n:]:
            excluded.append({'id': run['id'], 'reason': '缺少同条件的对侧重复执行'})
        if not n:
            continue
        matched_left.extend(l[:n]); matched_right.extend(r[:n])
        cases.append({'case_id': key[0], 'pairs': n, 'left': summarize(l[:n]), 'right': summarize(r[:n]),
                      'run_ids': {'left': [x['id'] for x in l[:n]], 'right': [x['id'] for x in r[:n]]}})
    a, b = summarize(matched_left), summarize(matched_right)
    versions = {side: sorted({(r['state'].get('rules_version', ''), r['state'].get('skills_version', '')) for r in rs})
                for side, rs in [('left', matched_left), ('right', matched_right)]}
    stable_versions = len(versions['left']) == len(versions['right']) == 1 and versions['left'] != versions['right']
    comparable = bool(cases) and stable_versions and a['evaluated'] == b['evaluated'] == a['runs'] and a['runs'] > 0
    conclusion = '已按固定条件配对；样本仅供逐题观察，需重复运行和保留集验证。' if comparable else '对照条件、版本声明或有效验证不足，暂不作提升判断。'
    delta = round(b['pass_rate'] - a['pass_rate'], 1) if comparable else None
    direction = 'insufficient' if not comparable or a['evaluated'] < 10 else 'up' if delta > 0 else 'down' if delta < 0 else 'flat'
    return {'evaluation_id': evaluation, 'left_variant': left, 'right_variant': right, 'left': a, 'right': b,
            'delta_pp': delta, 'direction': direction,
            'regressions': [c['case_id'] for c in cases if c['left']['pass_rate'] is not None and c['right']['pass_rate'] is not None and c['right']['pass_rate'] < c['left']['pass_rate']],
            'cases': cases, 'excluded': excluded, 'versions': versions, 'comparable': comparable, 'conclusion': conclusion}


def experiments(runs):
    groups = defaultdict(lambda: defaultdict(list))
    for run in runs:
        s = run['state']
        if s.get('evaluation_id') and s.get('variant'):
            groups[s['evaluation_id']][s['variant']].append(run)
    return [{'evaluation_id': key, 'variants': [{'name': name, **summarize(rs)} for name, rs in sorted(variants.items())],
             'runs': sum(len(rs) for rs in variants.values())} for key, variants in sorted(groups.items())]
