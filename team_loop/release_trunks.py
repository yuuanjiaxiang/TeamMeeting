"""Opt-in synchronization of plans down the organization tree, never of actuals or links."""
from collections import deque
import re

from .common import AppError, rows_to_list
from .database import write_audit


def advance(db, org):
    db.execute("""INSERT INTO rel_version(org,revision) VALUES(?,1)
        ON CONFLICT(org) DO UPDATE SET revision=revision+1""", (org,))


def detach_on_move(db, org):
    # A subscription belongs to one edge of the organization tree. Preserve
    # every local plan when moving to a parent with potentially identical codes.
    changed = db.execute("""UPDATE rel_trunk SET inherit_from=NULL,follow_name=0
        WHERE org=? AND (inherit_from IS NOT NULL OR follow_name=1)""", (org,)).rowcount
    reset = db.execute("""UPDATE rel_node SET follow_version=0,follow_test_plan=0,follow_pack_plan=0
        WHERE org=? AND (follow_version OR follow_test_plan OR follow_pack_plan)""", (org,)).rowcount
    if changed or reset:
        advance(db, org)


def catalog(db, org, query):
    """Only expose trunk identities from the current direct parent."""
    parent = db.execute("""SELECT p.id,p.name FROM org_units u JOIN org_units p ON p.id=u.parent_id
        WHERE u.id=? AND u.active=1 AND p.active=1""", (org,)).fetchone()
    local = rows_to_list(db.execute("""SELECT code,name,inherit_from FROM rel_trunk
        WHERE org=? ORDER BY code""", (org,)))
    choices = []
    if parent:
        choices = rows_to_list(db.execute("""SELECT code,name FROM rel_trunk WHERE org=? ORDER BY code""",
                                          (parent["id"],)))
    return dict(parent=dict(parent) if parent else None, available=choices, trunks=local)


def create_trunk(db, org, body):
    code, name = body.get("code"), body.get("name", "")
    if not all(isinstance(v, str) and re.fullmatch(r"[^\x00-\x1f]{0,160}", v.strip()) for v in (code, name)):
        raise AppError(400, "主干编码和名称最长 160 字")
    code = code.strip()
    if not code.strip("/ ") or " / " in code:
        raise AppError(400, "请填写主干编码，不能含「 / 」分隔符")
    if db.execute("SELECT 1 FROM rel_trunk WHERE org=? AND code=?", (org, code)).fetchone():
        raise AppError(409, "本团队已有该主干编码")
    db.execute("INSERT INTO rel_trunk(org,code,name) VALUES(?,?,?)", (org, code, name.strip() or code))
    return {"code": code}


def inherit(db, org, body):
    info = catalog(db, org, {})
    parent = info["parent"]
    if not parent or type(body.get("parent")) is not int or body["parent"] != parent["id"]:
        raise AppError(409, "直属上级已变化，请刷新后重新选择")
    names = {t["code"]: t["name"] for t in info["available"]}
    codes = body.get("codes")
    if not isinstance(codes, list) or any(not isinstance(code, str) or code not in names for code in codes):
        raise AppError(400, "只能选择直属上级的主干")
    # Unsubscribing freezes the last snapshot. The records have their own IDs and
    # may already have local features, tickets or confirmation history.
    db.execute("UPDATE rel_trunk SET inherit_from=NULL WHERE org=?", (org,))
    for code in sorted(set(codes)):
        db.execute("""INSERT INTO rel_trunk(org,code,name,inherit_from,follow_name) VALUES(?,?,?,?,1)
            ON CONFLICT(org,code) DO UPDATE SET inherit_from=excluded.inherit_from""",
                   (org, code, names[code], parent["id"]))
    updated = sync_plans(db, parent["id"], org)
    return {"codes": sorted(set(codes)), "updated": updated}


def sync_plans(db, parent, child):
    """Match stable trunk/node codes. A zero follow flag protects that one local field."""
    params = {"parent": parent, "child": child}
    before = db.total_changes
    db.execute("""UPDATE rel_trunk AS t SET name=p.name FROM rel_trunk p
        WHERE t.org=:child AND t.inherit_from=:parent AND t.follow_name=1
        AND p.org=:parent AND p.code=t.code AND t.name<>p.name""", params)
    # A plan can disappear when the parent records only actual dates or converts
    # an empty package into a feature. Keep local IDs/links but remove stale dates.
    db.execute("""UPDATE rel_node AS n SET
            test_plan=CASE WHEN follow_test_plan THEN NULL ELSE test_plan END,
            pack_plan=CASE WHEN follow_pack_plan THEN NULL ELSE pack_plan END
        WHERE n.org=:child AND ((follow_test_plan AND test_plan IS NOT NULL)
            OR (follow_pack_plan AND pack_plan IS NOT NULL))
        AND n.trunk IN (SELECT code FROM rel_trunk WHERE org=:child AND inherit_from=:parent)
        AND NOT EXISTS (SELECT 1 FROM rel_node p WHERE p.org=:parent AND p.trunk=n.trunk AND p.code=n.code
            AND (p.test_plan IS NOT NULL OR p.pack_plan IS NOT NULL))""", params)
    # Each copy is a normal local package, so reads, imports and references
    # continue to use the team's existing org + trunk + code keys.
    db.execute("""INSERT INTO rel_node(org,trunk,code,version,pack_plan,test_plan,
                                      follow_version,follow_pack_plan,follow_test_plan)
        SELECT :child,p.trunk,p.code,p.version,p.pack_plan,p.test_plan,1,1,1
        FROM rel_trunk t JOIN rel_node p ON p.org=t.inherit_from AND p.trunk=t.code
        WHERE t.org=:child AND t.inherit_from=:parent
          AND (p.test_plan IS NOT NULL OR p.pack_plan IS NOT NULL)
        ON CONFLICT(org,trunk,code) DO UPDATE SET
          version=CASE WHEN follow_version THEN excluded.version ELSE version END,
          pack_plan=CASE WHEN follow_pack_plan THEN excluded.pack_plan ELSE pack_plan END,
          test_plan=CASE WHEN follow_test_plan THEN excluded.test_plan ELSE test_plan END
        WHERE ((follow_version AND version<>excluded.version)
            OR (follow_pack_plan AND pack_plan IS NOT excluded.pack_plan)
            OR (follow_test_plan AND test_plan IS NOT excluded.test_plan))""", params)
    return db.total_changes - before


def propagate(db, org, user):
    """Push changed plans and invalidate child previews within the parent's transaction."""
    pending, seen = deque([org]), {org}
    while pending:
        source = pending.popleft()
        children = db.execute("""SELECT DISTINCT t.org FROM rel_trunk t JOIN org_units u ON u.id=t.org
            WHERE t.inherit_from=? AND u.parent_id=t.inherit_from AND u.active=1""", (source,)).fetchall()
        for row in children:
            child = row["org"]
            if child in seen:
                continue
            seen.add(child)
            count = sync_plans(db, source, child)
            if count:
                advance(db, child)
                write_audit(db, user, "releases.sync", "release", child, "同步上级主干计划",
                            {"parent": source, "updated": count})
                pending.append(child)
