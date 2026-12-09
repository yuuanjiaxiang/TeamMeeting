"""Read-only recommendations: never write project rules, Skills, or run commands."""
import hashlib


def proposal(key, title, step, runs):
    records = list({r['id']: r for r in runs}.values())
    reference = records[0]
    state, policy = reference['state'], reference['policy']
    evidence_ids = [r['id'] for r in records[:5]]
    evidence_gap = key in ('report_missing', 'snapshot_missing', 'policy_missing', 'evidence_missing', 'cpd_report_missing')
    flow = [step, '保持基线、出口断言和测试集不变，先记录可复现的输入与实际输出。',
            '由负责人另行决定是否采用建议；重新执行后采集新候选及完整回归结果。']
    skill = ('在 Skills 中补充证据检查清单：检查快照、测试集版本、必跑项及报告关联。缺证只报告未知，不声明通过。'
             if evidence_gap else '在相关 Skills 的故障处理步骤中补充：' + step + '记录预期/实际差异；不得通过放宽断言消除失败。')
    evaluation = 'proposal-' + hashlib.sha256((key + ':' + ','.join(map(str, evidence_ids))).encode()).hexdigest()[:10]
    controls = {k: state.get(k, '') for k in ('baseline_commit', 'environment_id', 'model_version', 'dataset_split')}
    plan = {'schema_version': 1, 'mode': 'observation-only', 'evaluation_id': evaluation,
            'source_run_ids': evidence_ids, 'task_type': state.get('task_type', policy.get('task_type', 'software')),
            'controls': controls, 'suite_version': policy.get('suite_version', ''), 'case_ids': policy.get('case_ids', []),
            'required_checks': policy.get('required_checks', ['build', 'deploy', 'test']),
            'variants': [{'variant': 'A', 'description': '现有流程 / Skills', 'rules_version': state.get('rules_version', ''), 'skills_version': state.get('skills_version', '')},
                         {'variant': 'B', 'description': '负责人确认后自行采用的单项改进', 'rules_version': '', 'skills_version': ''}],
            'repetitions_per_case': 3, 'minimum_evaluated_pairs_for_direction': 10,
            'guardrails': ['同题同条件等量重复，保留失败和未完成样本', '优先只改变流程或 Skills 中一项，记录两个版本',
                           '独立保留集与相邻回归不得用于调整断言', '对照结果不代表因果证明，不自动合入或发布']}
    missing = [k for k, v in controls.items() if not v]
    if not plan['suite_version'] or not plan['case_ids']:
        missing.append('测试集 / 必跑用例')
    draft = '\n'.join(['# 改进建议（只读草案，非已安装 Skill）', '', title,
                       '', '依据：执行编号 ' + ', '.join(map(str, evidence_ids)),
                       '范围：当前选定团队和统计时间窗。仅为规则提取的观察，尚未证明根因。',
                       '', '## 建议流程', *[f'{i}. {line}' for i, line in enumerate(flow, 1)],
                       '', '## 建议补充的 Skills 内容', skill,
                       '', '## A/B 验证', f'建议评测编号：{evaluation}',
                       'A 保留原方案，B 只改变一个因素；每题各运行至少 3 次。至少 10 对有效验证后显示观察方向。',
                       '固定问题、基线、环境、模型、保留集、出口测试集。失败/缺证样本都保留。',
                       '关注出口通过率、首次通过率、证据覆盖率、时长和逐题退化，不只看平均提升。',
                       '', '## 边界', '插件和看板不会修改工程、流程或 Skills，不会启动 A/B 命令，不会自动安装、发布或审核。'])
    return {'key': key, 'title': title, 'count': len(records), 'run_ids': evidence_ids, 'suggestion': step,
            'category': 'evidence' if evidence_gap else 'quality', 'flow': flow, 'skill_suggestion': skill,
            'ab_plan': plan, 'missing_controls': missing, 'draft': draft}
