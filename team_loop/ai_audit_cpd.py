"""CPD local result metadata, separate from independently structured exit evidence."""
import datetime as dt
import re
from .common import AppError

STAGES = ('word', 'develop', 'release')
ARTIFACTS = {'word': {'requirements.md', 'reviewed-requirements.md', 'review_report.md', 'wd2md-delivery.zip'},
             'develop': {'development.md'}, 'release': {'release-plan.md', 'cpd-delivery.zip'}}


def validate_snapshot(data):
    def fail():
        raise AppError(400, 'CPD 本地结果格式不正确')

    def string(value, pattern):
        if not isinstance(value, str) or not re.fullmatch(pattern, value):
            fail()
        return value

    def integer(value, maximum=10**18):
        if type(value) is not int or not 0 <= value <= maximum:
            fail()
        return value

    if data.get('source') != 'cpd-local':
        fail()
    clean = {'source': 'cpd-local', 'profile_id': string(data.get('profile_id'), r'\d{1,12}'),
             'workflow_id': string(data.get('workflow_id'), r'[a-f0-9]{16}'), 'stages': []}
    for key, pattern in [('baseline_commit', r'(?:[a-f0-9]{40,64})?'),
                         ('tested_candidate', r'(?:[a-f0-9]{64})?'), ('delivery_commit', r'(?:[a-f0-9]{40,64})?')]:
        clean[key] = string(data.get(key, ''), pattern)
    nodes = data.get('stages')
    if not isinstance(nodes, list) or len(nodes) != 3:
        fail()
    for stage, node in zip(STAGES, nodes):
        if not isinstance(node, dict) or node.get('name') != stage or node.get('status') not in ('pending', 'running', 'question', 'done', 'failed'):
            fail()
        item = {'name': stage, 'status': node['status'], 'skill': string(node.get('skill', ''), r'(?:[a-z0-9][a-z0-9-]{0,79})?'),
                'skill_sha256': string(node.get('skill_sha256', ''), r'(?:[a-f0-9]{64})?'), 'artifacts': []}
        for key in ('attempts', 'completed_attempts', 'failed_attempts', 'duration_ms', 'token_attempts'):
            item[key] = integer(node.get(key))
        if item['token_attempts'] > item['attempts'] or item['completed_attempts'] > item['attempts'] or item['failed_attempts'] > item['attempts']:
            fail()
        item['tokens'] = integer(node['tokens']) if node.get('tokens') is not None else None
        for key in ('started_at', 'ended_at'):
            value = node.get(key)
            if value is not None:
                if not isinstance(value, str) or len(value) > 40:
                    fail()
                try:
                    if dt.datetime.fromisoformat(value.replace('Z', '+00:00')).tzinfo is None:
                        fail()
                except (TypeError, ValueError):
                    fail()
            item[key] = value
        files = node.get('artifacts')
        if not isinstance(files, list) or len(files) > len(ARTIFACTS[stage]):
            fail()
        seen = set()
        for info in files:
            if not isinstance(info, dict) or info.get('name') not in ARTIFACTS[stage] or info['name'] in seen:
                fail()
            seen.add(info['name'])
            item['artifacts'].append({'name': info['name'], 'size': integer(info.get('size'), 64 * 1024 * 1024),
                                      'sha256': string(info.get('sha256'), r'[a-f0-9]{64}')})
        clean['stages'].append(item)
    return clean


def result(snapshot):
    nodes = snapshot['stages']
    release = nodes[-1]
    delivered = all(n['status'] == 'done' for n in nodes) and snapshot.get('tested_candidate') and any(
        f['name'] == 'cpd-delivery.zip' for f in release['artifacts'])
    outcome = 'completed' if delivered else 'failed' if any(n['status'] == 'failed' for n in nodes) else 'pending'
    counts = [n['tokens'] for n in nodes if n.get('tokens') is not None]
    return {'outcome': outcome, 'attempts': sum(n['attempts'] for n in nodes),
            'duration_ms': sum(n['duration_ms'] for n in nodes), 'tokens': sum(counts) if counts else None,
            'tokens_partial': any(n['token_attempts'] < n['attempts'] for n in nodes),
            'notice': 'CPD 平台落盘结果；已完成仅表示平台记录的交付完成，不替代逐用例出口验证。'}


def summary(runs):
    values = [result(r['state']['cpd']) for r in runs if r['state'].get('cpd')]
    counts = [v['tokens'] for v in values if v['tokens'] is not None]
    return {'runs': len(values), **{key: sum(v['outcome'] == key for v in values) for key in ('completed', 'failed', 'pending')},
            'attempts': sum(v['attempts'] for v in values), 'duration_ms': sum(v['duration_ms'] for v in values),
            'tokens': sum(counts) if counts else None}
