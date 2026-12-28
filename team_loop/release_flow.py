"""Explicit feature lifecycle changes. A fork belongs to a feature, a merge to one target."""
import re

from .common import AppError
from .release_import import Importer, InvalidRow, timestamp


def date_value(value, label):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise AppError(400, f"请检查{label}")
    try:
        return timestamp(value, label)
    except InvalidRow as exc:
        raise AppError(400, "：".join(exc.args)) from exc


def selected(db, org, table, pk):
    if type(pk) is not int or not 0 < pk < 2**63:
        raise AppError(400, "请选择有效的记录")
    row = db.execute(f"SELECT * FROM rel_{table} WHERE org=? AND id=?", (org, pk)).fetchone()
    if not row:
        raise AppError(404, "找不到所选记录")
    return row


def text_value(body, key, row, label, limit=160, required=True):
    value = body.get(key, row[key] or "")
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise AppError(400, f"请检查{label}，最长 {limit} 字")
    return value.strip()


def update_node(db, org, body):
    row = selected(db, org, "node", body.get("id"))
    version = text_value(body, "version", row, "版本号")
    if version != row["version"] and (" / " in version or db.execute(
            "SELECT 1 FROM rel_node WHERE org=? AND trunk=? AND (version=? OR code=?) AND id<>?",
            (org, row["trunk"], version, version, row["id"])).fetchone()):
        raise AppError(400, "版本号不能含「 / 」或与同一主干的其他版本冲突")
    status = text_value(body, "status", row, "版本状态", required=False)
    dates = {k: date_value(body.get(k, row[k]), label) for k, label in (
        ("test_plan", "计划转测"), ("tested", "实际转测"), ("packed", "实际出包"), ("pack_plan", "计划出包"))}
    stamp = next(filter(None, dates.values()), None)
    if not stamp:
        raise AppError(400, "至少保留一个转测或出包时间")
    if not dates["packed"] and db.execute(
            "SELECT 1 FROM rel_route WHERE org=? AND target=? AND confirmed=1 LIMIT 1",
            (org, row["id"])).fetchone():
        raise AppError(400, "已有确认随包的特性，不能清空实际出包时间")
    db.execute("""UPDATE rel_node SET
        follow_version=follow_version AND version=:version,
        follow_pack_plan=follow_pack_plan AND pack_plan IS :pack_plan,
        follow_test_plan=follow_test_plan AND test_plan IS :test_plan,
        version=:version, status=:status, test_plan=:test_plan,
        tested=:tested, packed=:packed, pack_plan=:pack_plan WHERE org=:org AND id=:id""",
        dict(dates, org=org, id=row["id"], version=version, status=status or None))
    return dict(target=row["id"], stamp=stamp)


def update_ticket(db, org, body):
    row = selected(db, org, "ticket", body.get("id"))
    number = text_value(body, "number", row, "工单号")
    title = text_value(body, "title", row, "工单内容", 1024)
    progress = text_value(body, "progress", row, "进展状态", required=False)
    if db.execute("""SELECT 1 FROM rel_ticket WHERE org=? AND kind=? AND source=?
            AND number=? AND id<>?""", (org, row["kind"], row["source"], number, row["id"])).fetchone():
        raise AppError(409, "同一来源已有此编号，请核对工单，不能覆盖其他记录")
    if row["number"] != number:
        db.execute("UPDATE rel_link SET sfds_auto=0 WHERE org=? AND ticket=?", (org, row["id"]))
    db.execute("UPDATE rel_ticket SET sfds_auto=0,number=?,title=?,progress=? WHERE org=? AND id=?",
               (number, title, progress or None, org, row["id"]))
    return dict(ticket=row["id"])


def check_times(forked, plan, merged):
    if forked and merged and merged[:10] < forked[:10]:
        raise AppError(400, "实际合入不能早于特性拉出时间")
    if forked and plan and not merged and plan[:10] < forked[:10]:
        raise AppError(400, "预计合入不能早于特性拉出时间")


def target_branch(writer, body, target):
    trunk = body.get("trunk") or (target["trunk"] if target else "")
    if not isinstance(trunk, str) or (target and trunk != target["trunk"]):
        raise AppError(400, "目标版本与所选分支不匹配")
    if not trunk or not writer.get("trunk", dict(code=trunk)):
        raise AppError(400, "请选择预计合入分支")
    return trunk


def record_return(writer, feature, revision, target, body, stamp):
    trunk = target_branch(writer, body, target)
    plan = date_value(body.get("plan"), "预计合入")
    merged = date_value(body.get("merged"), "实际合入")
    check_times(feature.get("forked_at"), plan, merged)
    key = dict(revision=revision["id"], trunk=trunk)
    if target:
        if writer.get("route", dict(revision=revision["id"], target=target["id"])):
            raise AppError(409, "此特性版本已关联该目标，请在原记录上更新合入时间")
        row = writer.save_route(revision["id"], target, feature_test_plan=stamp, plan=plan, merged=merged)
        return dict(route=row["id"], target=target["id"], stamp=row.get("merged") or row.get("plan") or stamp)
    if writer.get("intent", key):
        raise AppError(409, "已有该分支的待定版本，请在原计划上补充版本或合入时间")
    row = writer.put("intent", key, feature_test_plan=stamp, plan=plan, merged=merged)
    return dict(route=None, intent=row["id"], target=None, stamp=merged or plan or stamp or feature.get("forked_at"))


def add_target(db, org, body):
    feature = dict(selected(db, org, "feature", body.get("id")))
    target = selected(db, org, "node", body["target"]) if body.get("target") is not None else None
    writer = Importer(db, org, True)
    code = body.get("revision")
    revision = isinstance(code, str) and writer.get("revision", dict(feature=feature["id"], code=code))
    if not revision:
        raise AppError(400, "请选择此特性的子系统节点")
    stamp = date_value(body.get("time"), "特性转测时间")
    return dict(feature=feature["id"], **record_return(writer, feature, revision, target, body, stamp))


def update_intent(db, org, body):
    row = selected(db, org, "intent", body.get("id"))
    revision = selected(db, org, "revision", row["revision"])
    feature = dict(selected(db, org, "feature", revision["feature"]))
    target = selected(db, org, "node", body["target"]) if body.get("target") is not None else None
    writer = Importer(db, org, True)
    trunk = target_branch(writer, dict(body, trunk=body.get("trunk", row["trunk"])), target)
    if row["merged"] and trunk != row["trunk"]:
        raise AppError(400, "已登记实际合入，不能更换分支")
    times = {k: date_value(body.get(k, row[k]), label) for k, label in
             (("plan", "预计合入"), ("merged", "实际合入"), ("feature_test_plan", "特性转测"))}
    check_times(feature.get("forked_at"), times["plan"], times["merged"])
    if db.execute("SELECT 1 FROM rel_intent WHERE org=? AND revision=? AND trunk=? AND id<>?",
                  (org, row["revision"], trunk, row["id"])).fetchone():
        raise AppError(409, "该分支已有计划")
    db.execute("""UPDATE rel_intent SET trunk=:trunk,plan=:plan,merged=:merged,feature_test_plan=:feature_test_plan
                  WHERE org=:org AND id=:id""", dict(times, org=org, id=row["id"], trunk=trunk))
    if target:
        result = record_return(writer, feature, revision, target, dict(times, trunk=trunk), times["feature_test_plan"])
        return dict(feature=feature["id"], **result)
    return dict(feature=feature["id"], intent=row["id"], stamp=times["merged"] or times["plan"] or
                times["feature_test_plan"] or feature["forked_at"])


def update_origin(db, org, body):
    feature = selected(db, org, "feature", body.get("id"))
    node = selected(db, org, "node", body.get("origin", feature["origin"]))
    forked = date_value(body.get("forked_at", feature["forked_at"]), "实际拉出")
    if forked and db.execute("""SELECT 1 FROM rel_revision v JOIN rel_route r
            ON r.revision=v.id AND r.org=v.org WHERE v.org=?1 AND v.feature=?2 AND r.merged<substr(?3,1,10)
            UNION ALL SELECT 1 FROM rel_revision v JOIN rel_intent i ON i.revision=v.id AND i.org=v.org
            WHERE v.org=?1 AND v.feature=?2 AND i.merged<substr(?3,1,10) LIMIT 1""",
            (org, feature["id"], forked)).fetchone():
        raise AppError(400, "实际拉出不能晚于已有的实际合入时间")
    labels = [text_value(body, k, feature, label) for k, label in (
        ("name", "特性名称"), ("branch", "分支名"), ("subsystem", "子系统"))]
    db.execute("""UPDATE rel_feature SET origin=?,forked_at=?,name=?,branch=?,subsystem=?
                  WHERE org=? AND id=?""", (node["id"], forked, *labels, org, feature["id"]))
    return dict(feature=feature["id"], origin=node["id"], forked_at=forked)


def fork_feature(db, org, body):
    """Create a new branch without retargeting any existing feature by name."""
    origin = selected(db, org, "node", body.get("origin"))
    target = selected(db, org, "node", body["target"]) if body.get("target") is not None else None
    if "convert" in body:
        draft = selected(db, org, "node", body["convert"])
        inherited = any(draft[key] for key in ("follow_version", "follow_pack_plan", "follow_test_plan"))
        if inherited and db.execute("SELECT 1 FROM rel_trunk WHERE org=? AND code=? AND inherit_from IS NOT NULL",
                                    (org, draft["trunk"])).fetchone():
            raise AppError(409, "继承中的主干版本不能转为特性，请先取消该主干的继承")
        if (draft["id"] in (origin["id"], body.get("target")) or draft["trunk"] != origin["trunk"]
                or draft["code"] != draft["version"] or not draft["test_plan"]
                or any(draft[k] for k in ("pack_plan", "packed", "tested", "status"))):
            raise AppError(400, "只可将本主干的空白计划转为特性，来源和目标须另选节点")
        if db.execute("""SELECT 1 FROM rel_feature WHERE org=:org AND origin=:id
                UNION ALL SELECT 1 FROM rel_route WHERE org=:org AND target=:id
                UNION ALL SELECT 1 FROM rel_link WHERE org=:org AND (verified_at=:id OR delivered_at=:id)
                LIMIT 1""", {"org": org, "id": draft["id"]}).fetchone():
            raise AppError(409, "该版本已有关联记录，不能转为特性")
        version, stamp = draft["version"], draft["test_plan"]
    else:
        version, stamp = body.get("version"), body.get("time")
    if (not isinstance(version, str) or not re.fullmatch(r"[^\x00-\x1f]{1,160}", version.strip())
            or " / " in version):
        raise AppError(400, "请填写独立的特性版本号，最多 160 字，不能含「 / 」分隔符")
    version = version.strip()
    stamp = date_value(stamp, "特性转测时间")
    if not target and not body.get("trunk") and (stamp or body.get("plan") or body.get("merged")):
        raise AppError(400, "请为转测或合入排期选择目标分支")
    forked = date_value(body.get("forked_at"), "实际拉出")
    labels = {}
    for k, default in (("name", version), ("branch", version), ("subsystem", "特性分支")):
        v = body.get(k, "")
        if not isinstance(v, str) or len(v.strip()) > 160:
            raise AppError(400, "特性名称、分支名和子系统限 160 字")
        labels[k] = v.strip() or default
    writer = Importer(db, org, True)
    if (writer.get("feature", dict(code=version))
            or db.execute("SELECT 1 FROM rel_revision WHERE org=? AND code=?", (org, version)).fetchone()):
        raise AppError(409, "该特性编号或版本号已存在，请换一个名称，或在预设版本中关联已有特性")
    feature = writer.put("feature", dict(code=version), **labels, origin=origin["id"], forked_at=forked)
    revision = writer.put("revision", dict(feature=feature["id"], code=version))
    result = (record_return(writer, feature, revision, target, body, stamp) if target or body.get("trunk")
              else dict(route=None, target=None, stamp=forked, pending=revision["id"]))
    if "convert" in body:
        db.execute("DELETE FROM rel_node WHERE org=? AND id=?", (org, draft["id"]))
    return dict(feature=feature["id"], origin=origin["id"], version=version, **result)
