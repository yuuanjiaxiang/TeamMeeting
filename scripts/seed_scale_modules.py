#!/usr/bin/env python3
"""Supplement a disposable 100-person gray demo with release and four-map data."""

import argparse
from contextlib import closing
from datetime import date, timedelta
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.releases_demo import showcase
from scripts.seed_scale_mock import assert_gray_database, backup_database
from team_loop.atlas_access import Access, is_root
from team_loop.atlas_records import members, save
from team_loop.release_calendar import milestone
from team_loop.release_excel import NODES, TRUNKS, read_workbook, workbook
from team_loop.release_import import Importer


def month_start(today, offset):
    year, month = divmod(today.year * 12 + today.month - 1 + offset, 12)
    return date(year, month + 1, 1)


def release_batches(today):
    data, plans, tickets = showcase()
    # Extend the rolling three-node demo with a year of calendar context.
    for code, _ in data[TRUNKS]:
        for version in range(1, 11):
            transfer = month_start(today, version - 12) + timedelta(days=17)
            pack = transfer - timedelta(days=2)
            data[NODES].append([
                code, f"N{version:02}", f"V{version:02}", f"{pack} 10:00", f"{pack} 10:30",
                f"{transfer} 09:00", f"{transfer} 09:30", "已转测",
            ])
    return read_workbook(workbook(data)), plans, read_workbook(workbook(tickets))


def seed_releases(conn, unit, today, batches):
    org = unit["id"]
    for sheets in batches:
        report = Importer(conn, org, True).run(sheets)
        if report["invalid"]:
            raise ValueError(report["errors"][:3])
    for offset, version, label, note in [
        (-6, "B / V12", "出包评审", "核对随包特性与遗留问题"),
        (0, "C / V12", "转测复盘", "确认 EH 去重是否纳入下一包"),
        (7, "2B / V13", "接口冻结", "核对告警服务与网关接口"),
        (18, "B / V13", "合入预检", "检查特性验证证据与联调结果"),
    ]:
        milestone(conn, org, "POST", {
            "day": (today + timedelta(days=offset)).isoformat(), "time": "14:30",
            "version": version, "label": label, "note": f"[MOCK] {unit['name']} · {note}",
        })
    conn.execute("""INSERT INTO rel_version(org, revision) VALUES(?, 1)
        ON CONFLICT(org) DO UPDATE SET revision=revision+1""", (org,))


POSITIONS = [
    ("版本交付负责人", None, [4, 4, 5, 5, 5, 4], "独立主持跨团队版本评审"),
    ("现场保障主管", 0, [4, 5, 4, 4, 4, 4], "牵头两次夜班应急演练"),
    ("质量验证主管", 0, [5, 4, 5, 4, 4, 4], "承担下个版本的质量准入评审"),
    ("值班工程师", 1, [4, 4, 4, 3, 3, 2], "跟班完成故障定位和升级"),
    ("自动化验证工程师", 2, [5, 4, 4, 3, 3, 3], "补充并发告警回归场景"),
]


def seed_maps(conn, access, unit, ids, upper, today):
    org = unit["id"]
    upper_role, upper_goal = upper

    def day(offset):
        return (today + timedelta(days=offset)).isoformat()

    def add(kind, offset, **fields):
        data = dict(kind=kind, day=day(offset), org_id=org, **fields)
        return save(conn, access, data)["id"]

    roles = []
    for i, (title, parent, requirements, training) in enumerate(POSITIONS):
        roles.append(add(
            "role", -165, title=title, member_id=ids[i], requirements=requirements,
            parent_role_id=upper_role if parent is None else roles[parent],
            mentor=ids[parent] if parent is not None else None, backup=ids[i + len(POSITIONS)],
            readiness=("培养中", "可接任", "待培养")[i % 3], plan=training, review=day(18 + i),
        ))

    response = add(
        "goal", -55, title="缩短夜间告警首次响应时间", member_id=ids[1], goal_id=upper_goal,
        baseline=32, current=16 + org % 12, target=15, unit="分钟", due=day(25),
        measure="[MOCK] 近四周告警触发至值班确认的中位时长",
    )
    quality = add(
        "goal", -47, title="建立版本交付准入清单", mode="定性目标", stage="待验收",
        member_id=ids[2], criteria="每个包都能反查特性、SR、问题单和测试证据",
        update_note="[MOCK] 已抽查 B 和 C 主干，待完成 2B 主干演练。", due=day(12),
    )
    for goal, role, title, state, output, due in [
        (response, 3, "夜班通知链路演练", "已完成", "现场故障升级手册", -9),
        (response, 1, "跨班交接规则试运行", "进行中", "值班交接清单与响应时长对照", 9),
        (response, 4, "告警风暴压测", "受阻", "等待隔离环境开放，补充并发样本", 17),
        (quality, 2, "评审版本检查项", "已完成", "出包、转测和验证三类准入标准", -6),
        (quality, 0, "整机随包范围核对", "进行中", "待确认的特性清单", 6),
        (quality, 4, "固化验证回执", "计划中", "自动生成版本与证据索引", 12),
    ]:
        add("project", 1 if state == "计划中" else -27, title=title, member_id=ids[role],
            goal_id=goal, role_id=roles[role], output=output, due=day(due), state=state)

    for i, member in enumerate(ids):
        role = i % len(roles)
        topic = POSITIONS[role][3]
        for k, (offset, step) in enumerate([
            (-148, "观察首轮操作并整理步骤"), (-102, "完成独立操作和异常定位"),
            (-57, "牵头小组演练，完善交接规范"), (-14, "主导演示并协助同事独立复现"),
        ]):
            levels = [min(5, 2 + (i + org + j * 2) % 3 + (k + (j + i) % 2) // 2) for j in range(6)]
            add("assessment", offset, member_id=member, role_id=roles[role], levels=levels,
                evidence=f"[MOCK] {topic}：{step}。")
        add("milestone", -40 + i % 10, title=topic, member_id=member,
            note="[MOCK] 在 V11 复盘会上分享首轮实践，记录问题和改进点。",
            outcome="整理了可复用的操作清单，明确交接责任人。")
        add("follow", -21 + i % 14, title="阶段沟通 · 从协助到独立负责", member_id=member,
            note=f"[MOCK] 围绕「{topic}」讨论跨组配合，明确下一阶段的交付范围。",
            next_action="主持一次评审，同步依赖和验证标准。", review=day(3 + i), visibility="授权范围内")
        add("milestone", -4 - i % 4, title="版本评审经验分享", member_id=member,
            note=f"[MOCK] {unit['name']} 组内演示版本交付清单，现场演练交接。",
            outcome="检查步骤已纳入下轮演练。")

    themes = [
        ("交接接力赛", "模拟跨班交接，核对告警、联系人和现场证据。"),
        ("搭档互换日", "两人互换岗位，一起找出最难交接的环节。"),
        ("午间技术分享", "用一条真实问题单讲清定位思路。"),
        ("新人带教圆桌", "邀请新同事演示首次独立交付。"),
        ("团队徒步", "小组协作完成路线规划和定点打卡。"),
        ("版本复盘会", "分享本次版本里值得继续采用的做法。"),
    ]
    for month in range(-5, 1):
        for j in range(2 + (org + month) % 3):
            title, note = themes[(org + month + j) % len(themes)]
            activity = min(today, month_start(today, month) + timedelta(days=2 + 5 * j))
            add("activity", (activity - today).days, title=f"{unit['name']} · {title}", note="[MOCK] " + note)
    add("reflection", 0, note="[MOCK] 跨班协作更顺畅，下一步安排两组新人结对演练。")
    return roles[0], response


def check_demo(conn):
    names = {r[0] for r in conn.execute("SELECT username FROM users WHERE active=1")}
    expected = {"admin", "user"} | {f"mock{i:03}" for i in range(1, 99)}
    if names != expected:
        raise SystemExit("仅支持由初始演示账号和 mock001 至 mock098 组成的独立灰度库。")
    if conn.execute("""SELECT 1 FROM atlas_entries
            UNION ALL SELECT 1 FROM rel_trunk WHERE code != 'main'
            UNION ALL SELECT 1 FROM rel_feature
            UNION ALL SELECT 1 FROM rel_ticket
            UNION ALL SELECT 1 FROM rel_milestone LIMIT 1""").fetchone():
        raise SystemExit("已有地图或版本业务数据，停止补充，未覆盖任何记录。")


def populate(conn):
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN IMMEDIATE")
    check_demo(conn)
    root = dict(conn.execute("""SELECT id,username,role,user_type,classification_pending,display_name,active
        FROM users WHERE username='admin'""").fetchone())
    if not is_root(conn, root):
        raise SystemExit("初始演示管理员不是地图根管理员，停止补充。")
    units = [dict(r) for r in conn.execute("""SELECT id,parent_id,name FROM org_units
        WHERE active=1 ORDER BY id""")]
    today = date.today()
    batches = release_batches(today)
    links = {}
    for unit in units:
        org, parent = unit["id"], unit["parent_id"]
        ids = [person["id"] for person in members(conn, [org])]
        if len(ids) < 2 * len(POSITIONS):
            raise SystemExit(f"{unit['name']} 不足 10 位在册员工，无法安排主岗与后备，已取消。")
        access = Access(conn, root, units, org, ancestors=[parent] if parent else [])
        seed_releases(conn, unit, today, batches)
        links[org] = seed_maps(conn, access, unit, ids, links.get(parent, (None, None)), today)
    count = conn.execute("SELECT COUNT(DISTINCT member_id) FROM atlas_entries WHERE kind='assessment'").fetchone()[0]
    if count != 100 or conn.execute("PRAGMA foreign_key_check").fetchone() or conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise RuntimeError("成员覆盖或数据库校验失败，已取消。")
    print(f"{len(units)} 个团队，{count} 位成员；每个团队新增 5 条版本主干、5 个岗位、2 个目标、6 个项目。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path, help="独立百人灰度演示库路径")
    parser.add_argument("--apply", action="store_true", help="备份后写入；默认只在内存副本试跑")
    args = parser.parse_args()
    path = assert_gray_database(args.database)
    uri = path.as_uri() + ("?mode=rw" if args.apply else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as source:
        if args.apply:
            check_demo(source)
            print("备份：", backup_database(source, path))
            with source:
                populate(source)
            print("灰度库已更新。")
        else:
            with closing(sqlite3.connect(":memory:")) as copy:
                source.backup(copy)
                with copy:
                    populate(copy)
            print("内存试跑通过，未修改原库。")


if __name__ == "__main__":
    main()
