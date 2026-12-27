"""Explicit, exact-team delegation. Never change a user's system role or base user type."""
from . import star_oauth
from .atlas_access import is_root, eligible
from .common import AppError, connect, now_iso, read_json
from .database import organization_rows, write_audit

MODULES = ("meetings", "releases")


def install(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS sfds_approvals (
        id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER NOT NULL UNIQUE REFERENCES org_units(id) ON DELETE CASCADE,
        revision TEXT NOT NULL, granted_by INTEGER NOT NULL REFERENCES users(id), granted_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS module_admins (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        org_id INTEGER NOT NULL REFERENCES org_units(id) ON DELETE CASCADE,
        module_key TEXT NOT NULL CHECK(module_key IN ('meetings','releases')),
        granted_by INTEGER NOT NULL REFERENCES users(id), granted_at TEXT NOT NULL,
        UNIQUE(user_id,org_id,module_key))""")


def grants(conn, user):
    if not eligible(user) or user["role"] != "user" or not user.get("org_unit_id"):
        return {}
    result = {}
    for row in conn.execute("SELECT org_id,module_key FROM module_admins WHERE user_id=? ORDER BY module_key",
                            (user["id"],)):
        result.setdefault(row["org_id"], []).append(row["module_key"])
    return result


def number(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise AppError(400, "请选择有效的授权对象")
    return value


def integrations(db, worker, units):
    if not worker:
        return []
    records = []
    for unit in units:
        route = unit["path"].lower()
        team = worker.teams.get(route)
        if not team:
            continue
        org = unit["id"]
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rel_sfds_sync'").fetchone():
            status = db.execute("SELECT last_success,error FROM rel_sfds_sync WHERE org=?", (org,)).fetchone()
        else:
            status = None
        oauth = "oauth" in team
        rev = star_oauth.fingerprint(route, team, worker.interval) if oauth else None
        records.append(dict(org_id=org, mode="OAuth" if oauth else "Cookie", revision=rev,
                            enabled=not oauth or bool(star_oauth.approval(db, org, rev)),
                            pbiId=team["pbiId"], subSystem=team["subSystem"], intervalMinutes=worker.interval//60,
                            pageSize=team.get("pageSize", 10), timeoutSeconds=team.get("timeoutSeconds", 12),
                            **(dict(status) if status else {})))
    return records


def enable_worker(handler, conn, actor, units, worker):
    data = read_json(handler)
    if not isinstance(data, dict) or type(data.get("enabled")) is not bool:
        raise AppError(400, "请选择启用或停用任务")
    oid = number(data.get("org_id"))
    route = next((u["path"].lower() for u in units if u["id"] == oid), None)
    team = worker and worker.teams.get(route)
    if not team or not team.get("oauth"):
        raise AppError(400, "此团队没有可授权的 OAuth 任务")
    rev = star_oauth.fingerprint(route, team, worker.interval)
    if data.get("revision") != rev:
        raise AppError(409, "任务配置已变化，请重新确认")
    conn.execute("DELETE FROM sfds_approvals WHERE org_id=?", (oid,))
    if data["enabled"]:
        conn.execute("INSERT INTO sfds_approvals(org_id, revision, granted_by, granted_at) VALUES(?,?,?,?)",
                     (oid, rev, actor["id"], now_iso()))
    write_audit(conn, actor, "sfds.approval", "org_unit", oid, "变更 STAR 同步授权",
                dict(enabled=data["enabled"], pbiId=team["pbiId"], subSystem=team["subSystem"]), handler.client_address[0])
    conn.commit()
    if data["enabled"]:
        worker.schedule_now(route)
    return {"enabled": data["enabled"]}


def manage(handler, actor, method, parts):
    with connect() as conn:
        if method != "GET":
            conn.execute("BEGIN IMMEDIATE")
        if not is_root(conn, actor):
            raise AppError(403, "只有根管理员可以配置模块管理员")
        units = organization_rows(conn)
        worker = getattr(handler.server, "sfds_worker", None)
        if method == "POST" and parts == ["star"]:
            return enable_worker(handler, conn, actor, units, worker)
        orgs = {o["id"]: o["label_path"] for o in units}
        if method == "GET" and not parts:
            accounts = conn.execute("""SELECT id,display_name,username,org_unit_id FROM users
                WHERE role='user' AND active=1 AND classification_pending=0 AND user_type!='guest'
                ORDER BY display_name,username""")
            return dict(orgs=orgs, integrations=integrations(conn, worker, units),
                        users=[dict(a) for a in accounts if a["org_unit_id"] in orgs],
                        grants=[dict(r) for r in conn.execute("""SELECT g.id,g.org_id,g.module_key,g.user_id,
                            u.display_name,u.username,g.granted_at FROM module_admins g JOIN users u
                            ON u.id=g.user_id ORDER BY g.org_id,g.module_key,g.id""")])
        if method == "POST" and not parts:
            data = read_json(handler)
            if not isinstance(data, dict):
                raise AppError(400, "请提交授权信息")
            uid, oid = number(data.get("user_id")), number(data.get("org_id"))
            key = data.get("module_key")
            account = conn.execute("""SELECT role,active,classification_pending,user_type,org_unit_id
                                      FROM users WHERE id=?""", (uid,)).fetchone()
            if (not account or account["role"] != "user" or not eligible(dict(account))
                    or account["org_unit_id"] not in orgs or oid not in orgs or key not in MODULES):
                raise AppError(400, "请选择已分类的普通账号、有效团队和可授权模块")
            cursor = conn.execute("""INSERT INTO module_admins(user_id,org_id,module_key,granted_by,granted_at)
                VALUES(?,?,?,?,?) ON CONFLICT(user_id,org_id,module_key) DO NOTHING""",
                (uid, oid, key, actor["id"], now_iso()))
            if not cursor.rowcount:
                raise AppError(409, "该账号已经有此项授权")
            gid = cursor.lastrowid
            action, note = "grant", "授权模块管理员"
        elif method == "DELETE" and len(parts) == 1 and parts[0].isdecimal():
            gid = number(int(parts[0]))
            row = conn.execute("SELECT user_id,org_id,module_key FROM module_admins WHERE id=?", (gid,)).fetchone()
            if not row:
                raise AppError(404, "授权已不存在")
            uid, oid, key = row
            conn.execute("DELETE FROM module_admins WHERE id=?", (gid,))
            action, note = "revoke", "撤销模块管理员"
        else:
            raise AppError(404, "未知的授权操作")
        write_audit(conn, actor, "module_admin."+action, "module_admin", gid, note,
                    {"target": uid, "org": oid, "module": key}, handler.client_address[0])
        return {"id": gid}
