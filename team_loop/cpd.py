"""Roll up latest workflow snapshots, never count release and its phases twice."""
from collections import Counter
import json

NAMES = {"word": "文档转换", "develop": "自动开发", "release": "发布全程",
         "package": "出包", "deploy": "部署", "it": "IT 执行"}
ADVICE = {
    "word": "抽查失败文档的图片分流与转换报告，先用同类图样本验证，再批量重跑。",
    "develop": "执行前检查工作区、基线和已确认需求；把重复澄清项补进开发模板。",
    "release": "先核对发布计划、源码一致性与产物导出。缺少子阶段记录时，升级采集后再定位。",
    "package": "固定构建依赖并检查产物清单，先在干净目录复跑出包脚本。",
    "deploy": "部署前校验目标环境、可用空间和制品版本，增加部署后的健康检查。",
    "it": "先核对测试环境和 IT 命令退出原因，分开记录环境故障与用例断言失败。",
}
WAIT = {
    "question": ("等待澄清", "指定答疑人，集中处理待确认问题，并把反复出现的问题写入输入模板。"),
    "review": ("等待文稿确认", "安排固定复核时段，优先核对转换稿与原文中的关键图表。"),
    "pending_images": ("等待补图", "优先重试缺失图片、合并修订并检查剩余占位符。"),
    "ready": ("等待启动下一步", "确认前置产物和执行计划已齐备，再由负责人启动下一阶段。"),
}
STAGES = tuple(NAMES)


def summarize(rows, teams, now):
    totals, groups = Counter(), {}
    metrics = {key: Counter() for key in STAGES}
    waits, longest, failures = Counter(), Counter(), Counter()
    issues = []
    last_seen = 0
    for row in rows:
        team = row["org_unit_id"]
        status, stage = row["status"], row["stage"]
        counts = json.loads(row["stages"])
        last_seen = max(last_seen, row["last_seen"] or 0)
        if status == "archived":
            totals["archived"] += 1
            continue
        group = groups.setdefault(team, Counter())
        for key, values in counts.items():
            metrics[key].update(values)
        elapsed = max(0, now - row["updated"])
        stale = status == "running" and elapsed >= 7200
        if status in WAIT:
            waits[status] += 1
            longest[status] = max(longest[status], elapsed)
        if status == "failed":
            failures[stage] += 1
        if status in WAIT or stale or status in ("failed", "unverified"):
            issues.append({"team": teams[team], "source": row["source_name"],
                           "profile": row["profile"], "run": row["directory"], "stage": stage,
                           "status": "stale" if stale else status, "age": elapsed})
        for counter in (group, totals):
            counter["runs"] += 1
            counter["waiting" if status in WAIT else status] += 1
            counter["stale"] += int(stale)
            counter["recovered"] += int(status == "done" and any(counts[k]["failed"] for k in STAGES[:3]))
    stages, signals = [], []
    for key, counts in metrics.items():
        closed = counts["done"] + counts["failed"]
        stages.append({"key": key, "name": NAMES[key], **counts,
                       "avg_ms": round(counts["ms"] / counts["samples"]) if counts["samples"] else None,
                       "fail_pct": round(100 * counts["failed"] / closed, 1) if closed else None})
    # A release failure explained by a subphase should not generate a second top-level alert.
    for key in STAGES:
        failed = metrics[key]["failed"]
        if key == "release":
            failed = max(0, failed - sum(metrics[s]["failed"] for s in STAGES[3:]))
        if failed or failures[key]:
            signals.append({"title": NAMES[key] + (" · 未细分" if key == "release" else ""),
                            "evidence": f"失败 {failed} 次，当前 {failures[key]} 条运行停在此处",
                            "advice": ADVICE[key], "priority": (failures[key], failed)})
    for key in waits:
        name, advice = WAIT[key]
        signals.append({"title": name, "evidence": f"{waits[key]} 条，最长 {longest[key] // 60} 分钟未更新",
                        "advice": advice, "priority": (waits[key], 0)})
    if totals["stale"]:
        signals.append({"title": "运行状态待核实", "evidence": f'{totals["stale"]} 条运行超过 2 小时未更新',
                        "advice": "先检查采集队列和平台进程，再确认是否有长任务。未更新不等于失败。",
                        "priority": (totals["stale"], 0)})
    if totals["unverified"]:
        signals.append({"title": "交付证据不全", "evidence": f'{totals["unverified"]} 条缺少已测标记或交付包',
                        "advice": "核对已测候选与交付包是否被移动，确认前不计入可交付。", "priority": (totals["unverified"], 0)})
    timed = [s for s in stages[3:] if s.get("samples", 0) >= 3]
    if len(timed) >= 2:
        slow = max(timed, key=lambda s: s["avg_ms"])
        if slow["avg_ms"] > min(s["avg_ms"] for s in timed):
            signals.append({"title": slow["name"] + " · 发布中平均用时最长",
                            "evidence": f'{slow["samples"]} 次计时，平均 {slow["avg_ms"] / 1000:.1f} 秒',
                            "advice": "对照相同版本与环境的逐步耗时，区分执行开销和资源等待，再验证优化效果。",
                            "priority": (0, 0)})
    signals.sort(key=lambda item: item["priority"], reverse=True)
    for signal in signals:
        del signal["priority"]
    issues.sort(key=lambda item: (item["status"] != "failed", -item["age"]))
    return {"totals": totals, "stages": stages, "signals": signals, "issues": issues[:50],
            "issue_count": len(issues), "last_seen": last_seen or None,
            "teams": [{"id": key, "name": teams[key], **values} for key, values in groups.items()]}
