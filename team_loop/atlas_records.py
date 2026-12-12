"""Validated four-map records. All writes run inside the caller's SQLite transaction."""
import datetime as dt
import json
import math
import re
import sqlite3

from .atlas_access import below
from .common import AppError, now_iso
from .database import write_audit

AXES = ["专业深度", "问题解决", "交付执行", "协作影响", "规划判断", "培养他人"]
KINDS = dict(goal="business", project="business", role="organization", assessment="talent",
             milestone="talent", follow="talent", activity="climate", reflection="climate")
READY = ("待培养", "培养中", "可接任")
FIELDS = {
    "goal": ("title", "baseline", "current", "target", "unit", "measure", "due"),
    "project": ("title", "output", "due", "state"),
    "role": ("title", "requirements", "backup", "mentor", "readiness", "plan", "review"),
    "assessment": ("levels", "evidence"), "milestone": ("title", "note", "outcome"),
    "follow": ("title", "note", "next_action", "review", "visibility"),
    "activity": ("title", "note"), "reflection": ("note",),
}


def num(value, name="编号", zero=False):
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,15}", str(value)) or (not zero and int(value) < 1):
        raise AppError(400, f"{name}无效")
    return int(value)


def txt(value, name, limit=1200, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value.strip()) > limit or required and not value.strip():
        raise AppError(400, f"请检查{name}（最多 {limit} 字）")
    return value.strip()


def date(value, required=True):
    if not value and not required:
        return ""
    try:
        return dt.date.fromisoformat(str(value)).isoformat() if re.fullmatch(r"\d{4}-\d\d-\d\d", str(value)) else _bad_date()
    except ValueError:
        return _bad_date()


def _bad_date():
    raise AppError(400, "请输入有效日期")


def pick(value, options):
    if value not in options:
        raise AppError(400, "选项无效")
    return value


def marks(ids):
    return ",".join("?" for _ in ids) or "NULL"


def members(conn, ids):
    return [dict(r) for r in conn.execute(f"""SELECT m.id,m.name,m.title,u.id AS user_id,u.org_unit_id AS org_id
        FROM members m JOIN users u ON u.id=m.user_id LEFT JOIN user_types t ON t.key=u.user_type
        WHERE m.active=1 AND u.active=1 AND u.classification_pending=0 AND u.user_type!='guest'
        AND COALESCE(t.include_in_members,1)=1 AND u.org_unit_id IN ({marks(ids)})
        ORDER BY m.sort_order,m.name,m.id""", ids)]


def unpack(row):
    return {**{k: row[k] for k in ("id", "kind", "org_id", "member_id", "goal_id", "role_id", "parent_role_id", "author_id", "day", "version", "updated_at")},
            **json.loads(row["payload"])}


def records(conn, kinds, orgs, member=None):
    if not orgs:
        return []
    return [unpack(r) for r in conn.execute(f"""SELECT * FROM atlas_entries WHERE
        kind IN ({marks(kinds)}) AND org_id IN ({marks(orgs)})""" +
        (" AND member_id=?" if member is not None else "") + " ORDER BY day DESC,id DESC",
        [*kinds, *orgs] + ([member] if member is not None else []))]


def visible_record(row, actor):
    return row["kind"] != "follow" or row["visibility"] != "仅记录人" or row["author_id"] == actor


def role_parent(conn, a, eid, org, value):
    if not value:
        return None
    pid = num(value)
    row = conn.execute("SELECT kind,org_id FROM atlas_entries WHERE id=?",(pid,)).fetchone()
    if not row or row["kind"] != "role" or not below(a.units, org, row["org_id"]):
        raise AppError(400, "上级岗位必须属于本团队或其上层团队")
    a.require("organization", row["org_id"], ("read","edit"))
    if eid and conn.execute("""WITH RECURSIVE chain(id) AS (SELECT ? UNION
        SELECT e.parent_role_id FROM atlas_entries e JOIN chain c ON c.id=e.id WHERE e.parent_role_id IS NOT NULL)
        SELECT 1 FROM chain WHERE id=?""", (pid,eid)).fetchone():
        raise AppError(400, "不能把岗位移动到自己或自己的下级岗位下")
    return pid


def member_id(conn, value, orgs):
    if value in (None, "", 0):
        return None
    mid = num(value)
    if not any(m["id"] == mid for m in members(conn, orgs)):
        raise AppError(400, "请选择记录所属团队或已授权下级团队的在册员工")
    return mid


def linked(conn, access, kind, value, org):
    if not value:
        return None
    row = conn.execute("SELECT * FROM atlas_entries WHERE kind=? AND id=?", (kind, num(value))).fetchone()
    if not row or access.mode(KINDS[kind], row["org_id"]) not in ("read", "edit") or not below(access.units,org,row["org_id"]):
        raise AppError(403, "关联目标或岗位不在可用范围内")
    return row["id"]


def save(conn, a, data, eid=None):
    old = conn.execute("SELECT * FROM atlas_entries WHERE id=?", (eid,)).fetchone() if eid else None
    if eid and not old:
        raise AppError(404, "记录不存在")
    kind = old["kind"] if old else pick(data.get("kind"), tuple(KINDS))
    org = old["org_id"] if old else num(data.get("org_id"))
    mode = a.mode(KINDS[kind], org)
    if mode != "edit" and a.personal(org) and kind in ("milestone","follow"):
        person = next((m for m in members(conn,[org]) if m["user_id"]==a.user["id"]),None)
        if not person or num(data.get("member_id")) != person["id"] or old and old["author_id"] != a.user["id"]:
            raise AppError(403,"仅可记录自己的关键事项和沟通")
    else:
        a.require(KINDS[kind], org)
    if old and (not visible_record(unpack(old),a.user["id"]) or kind == "follow" and old["author_id"] != a.user["id"]):
        raise AppError(403,"沟通纪要仅记录人可以修改")
    if old and num(data.get("version")) != old["version"]:
        raise AppError(409, "记录已更新，请刷新后再编辑")
    if old and kind == "assessment":
        raise AppError(409, "评估快照不可覆盖，请新增下一次评估")
    if old and (data.get("kind", kind) != kind or num(data.get("org_id", org)) != org):
        raise AppError(400, "不能更换记录类型或团队")
    day = date(data.get("day"))
    roster = [n for n in a.ids(KINDS[kind]) if below(a.units,n,org)] if kind in ("goal","project","role") else [org]
    def person(field):
        value = data.get(field)
        prior = (old["member_id"] if field=="member_id" else json.loads(old["payload"]).get(field)) if old else None
        return prior if prior and prior == value else member_id(conn,value,roster)
    mid = person("member_id")
    if old and KINDS[kind]=="talent" and old["member_id"]!=mid:
        raise AppError(400,"不能更换人才记录的归属员工")
    if kind in ("assessment", "follow", "milestone") and not mid:
        raise AppError(400, "请选择成员")
    def unchanged(field):
        return old and old[field] and data.get(field) == old[field]
    gid = old["goal_id"] if unchanged("goal_id") else linked(conn,a,"goal",data.get("goal_id"),org) if kind=="project" else None
    rid = old["role_id"] if unchanged("role_id") else linked(conn,a,"role",data.get("role_id"),org) if kind in ("project","assessment") else None
    pid = old["parent_role_id"] if unchanged("parent_role_id") else role_parent(conn,a,eid,org,data.get("parent_role_id")) if kind=="role" else None
    payload = {}
    fields = FIELDS[kind]
    if kind == "goal":
        payload["mode"] = pick(data.get("mode", "量化目标"), ("量化目标", "定性目标"))
        if payload["mode"] == "定性目标":
            fields = ("title", "due", "criteria", "update_note")
            payload["stage"] = pick(data.get("stage"), ("计划中", "进行中", "受阻", "待验收", "已验收"))
    for key in fields:
        v = data.get(key)
        if key in ("requirements", "levels"):
            if not isinstance(v, list) or len(v) != 6 or any(type(x) is not int or not 1 <= x <= 5 for x in v):
                raise AppError(400, "六项能力均需填写 1 至 5 的整数")
        elif key in ("baseline", "current", "target"):
            try:
                v = float(v)
            except (ValueError, TypeError):
                raise AppError(400, "基线、当前值和目标值必须是数字") from None
            if not math.isfinite(v) or abs(v) > 1e15:
                raise AppError(400, "指标数值超出范围")
        elif key in ("due", "review"):
            v = date(v, key == "due")
            if v and v < day:
                raise AppError(400, "截止或复核日期不能早于开始日期")
        elif key in ("mentor", "backup"):
            v = person(key)
        elif key == "readiness":
            v = pick(v, READY)
        elif key == "state":
            v = pick(v, ("计划中", "进行中", "已完成", "受阻"))
        elif key == "visibility":
            v = pick(v, ("仅记录人", "授权范围内"))
        else:
            v = txt(v, {"criteria":"验收标准","evidence":"评估依据","title":"名称","note":"记录","unit":"单位"}.get(key, key),
                    100 if key in ("title", "unit") else 1200, key in ("title", "evidence", "note", "unit", "criteria"))
        payload[key] = v
    if kind == "role" and mid and payload["backup"] == mid:
        raise AppError(400, "主岗与后备不能是同一人")
    stamp = now_iso()
    packed = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    try:
        if old:
            conn.execute("""UPDATE atlas_entries SET member_id=?,goal_id=?,role_id=?,parent_role_id=?,day=?,payload=?,updated_at=?,
                            version=version+1 WHERE id=?""", (mid,gid,rid,pid,day,packed,stamp,eid))
        else:
            eid = conn.execute("""INSERT INTO atlas_entries(kind,org_id,member_id,goal_id,role_id,parent_role_id,day,payload,
                author_id,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""", (kind,org,mid,gid,rid,pid,day,packed,a.user["id"],stamp)).lastrowid
    except sqlite3.IntegrityError as e:
        if kind == "assessment":
            raise AppError(409, "该成员当日已有评估快照") from e
        raise
    row = unpack(conn.execute("SELECT * FROM atlas_entries WHERE id=?", (eid,)).fetchone())
    conn.execute("INSERT INTO atlas_versions VALUES(?,?,?,?,?)", (eid,row["version"],a.user["id"],stamp,
                 json.dumps(row, ensure_ascii=False)))
    write_audit(conn, a.user, "atlas.save", "atlas_entry", eid, "更新四张地图记录", {"org":org,"kind":kind,"version":row["version"]})
    return {"id":eid, "version":row["version"]}
