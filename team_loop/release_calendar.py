"""Annual delivery calendar. A manual label never changes a transfer schedule."""
from datetime import date
import re

from .common import AppError, now_iso, rows_to_list
from .release_flow import selected
from .release_queries import JOIN


def year(db, org, query):
    value = query.get("year", "")
    if not re.fullmatch("[0-9]{4}", value) or int(value) < 1900:
        raise AppError(400, "请选择有效的年份")
    params = {"org": org, "start": value+"-01-01", "end": value+"-12-31 23:59"}
    # Only transfer dates belong here. The timeline can also use a package date
    # for positioning, and a late actual transfer may fall in another year.
    main = db.execute("""SELECT id,trunk,version,test_plan,tested,follow_test_plan FROM rel_node WHERE org=:org
        AND (test_plan BETWEEN :start AND :end OR tested BETWEEN :start AND :end)""", params)
    features = db.execute("""SELECT r.id AS route,r.feature_test_plan AS stamp,
        v.code AS version,f.branch,n.trunk,n.version AS main_version""" + JOIN +
        " WHERE r.org=:org AND r.feature_test_plan BETWEEN :start AND :end", params)
    labels = db.execute("""SELECT id,day,time,label,version,note FROM rel_milestone
        WHERE org=:org AND deleted_at IS NULL AND day BETWEEN :start AND :end
        ORDER BY day,time,id""", params)
    trunks = db.execute("SELECT code,name,inherit_from FROM rel_trunk WHERE org=? ORDER BY code", (org,))
    return dict(year=value, trunks=rows_to_list(trunks), nodes=rows_to_list(main), feature_plans=rows_to_list(features),
                milestones=rows_to_list(labels))


def milestone(db, org, method, body):
    if method != "POST":
        old = selected(db, org, "milestone", body.get("id"))
        if old["deleted_at"]:
            raise AppError(404, "找不到该日历标记")
        if method == "DELETE":
            db.execute("UPDATE rel_milestone SET deleted_at=? WHERE org=? AND id=?",
                       (now_iso(), org, old["id"]))
            return {"id": old["id"]}

    fields = {}
    for key, title, limit in (("day", "日期", 10), ("time", "时间", 5),
                              ("label", "标签", 32), ("version", "版本号", 160), ("note", "备注", 300)):
        raw = body.get(key, "")
        if not isinstance(raw, str) or len(raw.strip()) > limit:
            raise AppError(400, f"请检查{title}，最长 {limit} 字")
        fields[key] = raw.strip()
    if not fields["label"]:
        raise AppError(400, "请输入标签或选择常用节点")
    try:
        day = date.fromisoformat(fields["day"])
        if day.isoformat() != fields["day"] or day.year < 1900:
            raise ValueError
    except ValueError:
        raise AppError(400, "请选择有效的日期") from None
    if fields["time"] and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", fields["time"]):
        raise AppError(400, "时间格式应为 HH:MM")
    fields.update(org=org, id=old["id"] if method == "PATCH" else 0)
    if db.execute("""SELECT 1 FROM rel_milestone WHERE org=:org AND day=:day AND time=:time
        AND label=:label AND version=:version AND deleted_at IS NULL AND id<>:id""", fields).fetchone():
        raise AppError(409, "该日期、时间和版本下已有同名标记，请直接编辑")
    if method == "POST":
        row = db.execute("""INSERT INTO rel_milestone(org,day,time,label,version,note)
            VALUES(:org,:day,:time,:label,:version,:note)""", fields)
        return {"id": row.lastrowid}
    db.execute("""UPDATE rel_milestone SET day=:day,time=:time,label=:label,version=:version,note=:note
        WHERE org=:org AND id=:id""", fields)
    return {"id": old["id"]}
