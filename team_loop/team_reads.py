"""Extra organization reads never extend membership or coordination scopes."""
from pathlib import Path

from .database import AppError

MODULES = ("members", "releases")


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='team_read_grants'").fetchone()


def attach(db, users):
    by_id = {u["id"]: u for u in users}
    for u in users:
        u["team_reads"] = []
    if installed(db):
        for row in db.execute("SELECT user_id,org_id,module FROM team_read_grants ORDER BY org_id,module"):
            if row["user_id"] in by_id:
                by_id[row["user_id"]]["team_reads"].append(dict(row))


def save(db, key, grants):
    if not isinstance(grants, list):
        raise AppError(400, "只读团队格式不正确")
    account = db.execute("""SELECT org_unit_id FROM users WHERE id=? AND role='user'
        AND active=1 AND classification_pending=0 AND user_type<>'guest'""", (key,)).fetchone()
    if grants and not account:
        raise AppError(400, "请为已分类的普通成员设置只读团队")
    db.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))
    db.execute("DELETE FROM team_read_grants WHERE user_id=?", (key,))
    for item in grants:
        if not isinstance(item, dict) or type(item.get("org_id")) is not int:
            raise AppError(400, "只读团队编号不正确")
        org = item["org_id"]
        if (org == account["org_unit_id"] or item.get("module") not in MODULES or
                not db.execute("SELECT 1 FROM org_units WHERE id=? AND active=1", (org,)).fetchone()):
            raise AppError(400, "只读授权仅限其他有效团队的成员和版本模块")
        db.execute("INSERT OR IGNORE INTO team_read_grants(user_id,org_id,module) VALUES(?,?,?)",
                   (key, org, item["module"]))


def teams(db, user, units, accessible):
    if not user or user.get("role") == "admin" or not user.get("active") or len(units) == len(accessible):
        return []
    public = [r[0] for r in db.execute("""SELECT module_key FROM module_permissions
        WHERE user_type_key='guest' AND can_view=1 AND module_key NOT IN ('dashboard','users','system','team-maps')
        ORDER BY module_key!='members',module_key""")]
    permitted = {u["id"]: list(public) for u in units if u["id"] not in accessible}
    if not user.get("classification_pending") and user.get("user_type") != "guest" and installed(db):
        for org, module in db.execute("""SELECT g.org_id,g.module FROM team_read_grants g
            JOIN module_permissions p ON p.user_type_key=? AND p.module_key=g.module AND p.can_view=1
            WHERE g.user_id=? AND g.module IN ('members','releases') ORDER BY g.org_id,g.module""",
            (user["user_type"], user["id"])):
            if org in permitted and module not in permitted[org]:
                permitted[org].append(module)
    fields = ("id", "parent_id", "name", "label_path", "path", "route")
    return [dict({k: unit[k] for k in fields}, read_only=True, guest_only=modules == public, read_modules=modules)
            for unit in units if (modules := permitted.get(unit["id"]))]
