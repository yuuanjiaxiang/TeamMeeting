"""Run a standalone local release demo with a fresh, disposable database."""
import argparse
from datetime import date, timedelta
import os
from pathlib import Path
import sys
import tempfile


def showcase():
    """A rolling 12-week window, including a shared bug and a partially delivered feature."""
    from team_loop.release_excel import TRUNKS, NODES, FEATURES, ROUTES, SRS, ISSUES, TICKETS
    from team_loop.release_import import preset_rows

    today = date.today()

    def stamp(day, hour=9):
        return f"{today + timedelta(days=day)} {hour:02}:00"

    trunks = [["A", "旗舰系列"], ["B", "标准系列"], ["C", "行业系列"], ["2A", "新平台旗舰"], ["2B", "新平台标准"]]
    data = {TRUNKS: trunks, NODES: [], FEATURES: [], ROUTES: [], SRS: [], ISSUES: []}
    for trunk, _ in trunks:
        for version, day in ((11, -35), (12, -3), (13, 28)):
            data[NODES].append([trunk, f"N{version}", f"V{version}", stamp(day-2, 10),
                                stamp(day-2, 11) if day < 0 else "", stamp(day),
                                stamp(day, 10) if day < 0 else "", "已转测" if day < 0 else "计划中"])

    # Each triple is a separate destination, actual merge offset and package confirmation.
    cases = [
        ("B-F01", "告警服务", "EH 重复告警去重", "eh-dedup", "保留独立故障，单次事件只上报一次",
         [("B", -10, True), ("C", -7, False), ("2B", None, False)]),
        ("A-F02", "日志服务", "离线日志补传", "log-sync", "恢复连接后按序补传缺失日志",
         [("A", -9, True), ("B", -8, True)]),
        ("C-F03", "接入网关", "重连退避策略", "retry", "限制并发重连时的请求峰值",
         [("C", -8, True), ("2A", None, False)]),
        ("B-F04", "配置中心", "批量参数校验", "config", "导入参数时标明错误行号", [("B", -6, False)]),
        ("B-F05", "数据平台", "报表增量导出", "export", "只导出上次同步后发生变更的记录", [("B", -9, True)]),
        ("A-F06", "接入网关", "超时重试", "timeout", "按链路类型配置超时上限", [("A", -6, False)]),
        ("2A-F07", "设备管理", "设备分组", "groups", "新增按区域和型号分组的视图", [("2A", -8, True)]),
        ("2B-F08", "运维平台", "巡检报告归档", "archive", "按月自动归档设备巡检报告", [("2B", -9, True)]),
        ("B-F09", "告警服务", "历史告警检索", "search", "支持按错误码精确检索", [("B", None, False)]),
    ]
    scheduled, tickets = {}, []
    for i, (code, subsystem, name, branch, description, targets) in enumerate(cases, 1):
        source = code.split("-")[0]
        origin = 12 if i == 9 else 11
        data[FEATURES].append([subsystem, code, name, "feature/"+branch, source, f"N{origin}", code,
                               stamp(-2 if origin == 12 else -33+i, 14)])
        for trunk, merged, confirmed in targets:
            future = merged is None
            version = 13 if future else 12
            node = f"N{version}"
            ref = [code, code, trunk, node]
            data[ROUTES].append([*ref, stamp(19 if future else -10), stamp(merged, 16) if merged else "",
                                 "是", "是" if confirmed else "否"])
            sr = f"SR-{1023+i}"
            issue, title = ("DI-208", "断链恢复后日志和告警重复") if i <= 2 else (f"DI-{208+i}", name+"边界异常")
            data[SRS].append(["研发", sr, description, "开发中" if i == 9 else "已开发", *ref, "UT+IT",
                              "已验证" if confirmed else "未验证", node if confirmed else "",
                              "已交付" if confirmed else "未交付", node if confirmed else ""])
            data[ISSUES].append(["DTS", issue, title, "待回归" if len(targets) > 1 or not confirmed else "已关闭", *ref])
            main = f"{trunk} / V{version}"
            tickets.append([code, sr, issue, main])
            if i <= 2:
                key = (main, version)
                scheduled.setdefault(key, []).append(dict(version=code, feature=True,
                                                           time=stamp(12 if future else (-19 if trunk == source else -12))))
    rows = []
    for (main, version), features in scheduled.items():
        rows.append(dict(version=main, feature=False, time=stamp(28 if version == 13 else -3)))
        rows.extend(features)
    return data, preset_rows(rows), {TICKETS: tickets}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8026)
    parser.add_argument("--showcase", action="store_true", help="Show related feature branches around today's date")
    args = parser.parse_args()
    port = args.port
    directory = Path(tempfile.mkdtemp(prefix="team-loop-releases-"))
    os.environ.update(TEAM_LOOP_DATA_DIR=str(directory), TEAM_LOOP_DB_PATH=str(directory/"demo.db"),
                      TEAM_LOOP_BACKUP_DIR=str(directory/"backups"), TEAM_LOOP_ENV="gray")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import server
    from team_loop.release_excel import read_workbook, workbook, ROUTES
    from team_loop.release_example import example
    from team_loop.release_import import Importer
    server.init_db()
    if args.showcase:
        data, plans, tickets = showcase()
        batches = [read_workbook(workbook(data)), plans, read_workbook(workbook(tickets))]
    else:
        batches = [read_workbook(workbook(example(scale=True)))]
    with server.connect() as db:
        org = next(unit["id"] for unit in server.organization_rows(db) if unit["path"] == "ess")
        for sheets in batches:
            report = Importer(db, org, True).run(sheets)
            if report["invalid"]:
                raise ValueError(report["errors"])
    with server.BoundedThreadingHTTPServer(("127.0.0.1", port), server.Handler) as httpd:
        print(f"{len(batches[0][ROUTES])} routes: http://127.0.0.1:{port}/org/ess?view=releases", flush=True)
        httpd.serve_forever()


if __name__ == "__main__":
    main()
