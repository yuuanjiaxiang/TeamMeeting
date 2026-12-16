"""Optional example workbook. Only explicit imports create live data."""
from datetime import date, timedelta

from .release_excel import PLAN, TICKETS, TRUNKS, NODES, FEATURES, ROUTES, SRS, ISSUES


def plan_example():
    today = date.today()
    def stamp(offset, hour):
        return f"{today + timedelta(days=offset)} {hour}:00"

    return {PLAN: [
        ["V1.0", stamp(-14, "09")],
        ["  V1.0-F01", stamp(-18, "10")],
        ["V1.1", stamp(7, "09")],
        ["  V1.1-F01", stamp(-2, "14")],
        ["  V1.1-F02", stamp(3, "10")],
        ["V1.2", stamp(28, "09")],
    ]}


def ticket_example():
    return {TICKETS: [
        ["V1.1-F01", "SR-001", "DI-001", "V1.1", "同步离线记录", "重连后记录缺失"],
        ["V1.1-F01", "SR-001", "DI-002", "", "", "重复同步"],
        ["V1.1-F02", "SR-002", "", "", "支持批量导出", ""],
    ]}


def example(year=2026, scale=False):
    data = {key: [] for key in (TRUNKS, NODES, FEATURES, ROUTES, SRS, ISSUES)}
    data[FEATURES].extend([
        ["告警服务", "F-101", "告警去重", "feature/eh-dedup", "A", "N10", "D01"],
        ["告警服务", "F-101", "告警去重", "feature/eh-dedup", "A", "N10", "D02"],
        ["日志服务", "F-207", "日志补传", "feature/log-sync", "B", "N10", "D01"],
    ])
    for trunk, feature, rev, confirmed in (("A", "F-101", "D02", "是"), ("B", "F-101", "D02", "否"),
                                            ("B", "F-207", "D01", "是")):
        data[ROUTES].append([feature, rev, trunk, "N11", f"{year}-11-09", f"{year}-11-10", "是", confirmed])
        data[ISSUES].append(["DTS", "DI-108", "断链后日志与告警重复", "处理中", feature, rev, trunk, "N11"])
        if feature == "F-101":
            data[SRS].append(["研发", "SR-1024", "保留独立故障，消除重复上报", "已开发", feature, rev,
                              trunk, "N11", "UT+IT", "已验证" if trunk == "A" else "未验证",
                              "N11" if trunk == "A" else "", "未交付"])
    for i, trunk in enumerate("ABCD"):
        data[TRUNKS].append([trunk, ["旗舰系列", "标准系列", "行业系列", "轻量系列"][i]])
        for month in range(1, 13):
            prefix, node = f"{year}-{month:02}", f"N{month:02}"
            done = month != 12
            data[NODES].append([trunk, node, f"V{month:02}", prefix+"-15 10:00", prefix+"-15 11:30" if done else "",
                                prefix+"-18 09:00", prefix+"-18 09:00" if done else "", "已转测" if done else "计划中"])
            if not scale:
                continue
            count = 62 if (trunk, month) == ("B", 11) else 42 + (i*13 + month*7) % 22
            for j in range(count):
                code = f"F-{trunk}{month:02}{j:03}"
                subsystem = ["接入网关", "日志服务", "数据平台", "配置中心", "告警服务", "设备管理", "运维平台"][j % 7]
                topic = ["超时恢复", "流量控制", "事件追踪", "任务调度", "配置校验", "消息重试", "状态监测", "缓存优化"][j % 8]
                data[FEATURES].append([subsystem, code, f"{subsystem} · {topic}", "feature/"+code, trunk,
                                       f"N{max(1, month-1):02}", "D01"])
                actual = done and j >= (4 if trunk == "B" and month == 11 else (month+i) % 6)
                data[ROUTES].append([code, "D01", trunk, node, prefix+"-09", prefix+"-10" if actual else "",
                                     "是", "是" if actual else "否"])
                data[SRS].append(["研发", "SR-"+code[2:], topic+"策略适配", "已开发", code, "D01", trunk, node,
                                  "UT+IT", "未验证", "", "未交付"])
    return data
