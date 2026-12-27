"""Four-map authorization. Account identity is stable across account and employee-ID renames."""
from .common import AppError

MAPS = ("business", "organization", "talent", "climate")


def install(conn):
    # Pin once; a missing bootstrap account must never elect another admin on restart.
    for sql in (
        """CREATE TABLE IF NOT EXISTS atlas_authority (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), user_id INTEGER UNIQUE REFERENCES users(id))""",
        """INSERT OR IGNORE INTO atlas_authority VALUES
            (1,(SELECT id FROM users WHERE id=1 AND role='admin'))""",
        """CREATE TABLE IF NOT EXISTS atlas_grants (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id),
            org_id INTEGER NOT NULL REFERENCES org_units(id), map_key TEXT NOT NULL,
            mode TEXT NOT NULL CHECK(mode IN ('read','edit','self')),
            subtree INTEGER NOT NULL CHECK(subtree IN (0,1)), granted_by INTEGER NOT NULL REFERENCES users(id),
            version INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL, UNIQUE(user_id,org_id,map_key))""",
        """CREATE TABLE IF NOT EXISTS atlas_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, org_id INTEGER NOT NULL REFERENCES org_units(id),
            member_id INTEGER REFERENCES members(id), goal_id INTEGER REFERENCES atlas_entries(id),
            role_id INTEGER REFERENCES atlas_entries(id), parent_role_id INTEGER REFERENCES atlas_entries(id),
            day TEXT NOT NULL, payload TEXT NOT NULL,
            author_id INTEGER NOT NULL REFERENCES users(id), updated_at TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1)""",
        "CREATE INDEX IF NOT EXISTS atlas_entries_scope ON atlas_entries(kind,org_id,day,id)",
        """CREATE UNIQUE INDEX IF NOT EXISTS atlas_assessment_day ON atlas_entries(member_id,day)
            WHERE kind='assessment'""",
        """CREATE TABLE IF NOT EXISTS atlas_versions (
            entry_id INTEGER NOT NULL REFERENCES atlas_entries(id), version INTEGER NOT NULL,
            actor_id INTEGER NOT NULL REFERENCES users(id), changed_at TEXT NOT NULL,
            snapshot TEXT NOT NULL, PRIMARY KEY(entry_id,version))""",
        "CREATE INDEX IF NOT EXISTS atlas_roles_parent ON atlas_entries(parent_role_id) WHERE kind='role'",
    ):
        conn.execute(sql)


def eligible(user):
    return bool(user and user.get("active") and not user.get("classification_pending") and user.get("user_type") != "guest")


def is_root(conn, user):
    return bool(eligible(user) and user.get("role") == "admin" and conn.execute(
        "SELECT 1 FROM atlas_authority WHERE singleton=1 AND user_id=?", (user["id"],)).fetchone())


def session_access(conn, user):
    if not eligible(user):
        return False, False, False
    root = is_root(conn, user)
    row = conn.execute("SELECT COUNT(*),MAX(mode='edit') FROM atlas_grants WHERE user_id=?", (user["id"],)).fetchone()
    return root, root or bool(row[0]), root or bool(row[1])


def protect_identities(conn, actor, ids):
    if is_root(conn, actor) or not ids:
        return
    marks = ",".join("?" for _ in ids)
    if conn.execute(f"""SELECT 1 FROM (SELECT user_id FROM atlas_authority UNION SELECT user_id FROM atlas_grants
                        UNION SELECT user_id FROM module_admins)
                        WHERE user_id IN ({marks}) LIMIT 1""", list(ids)).fetchone():
        raise AppError(403, "只有根管理员可以管理根账号、地图白名单账号和模块管理员账号")


def below(units, child, parent):
    seen = set()
    while child in units and child not in seen:
        if child == parent:
            return True
        seen.add(child)
        child = units[child]["parent_id"]
    return False


class Access:
    def __init__(self, conn, user, units, selected, *, ancestors=()):
        self.user = user
        self.root = is_root(conn, user)
        self.units = {u["id"]: u for u in units}
        self.selected = selected
        self.ancestors = [n for n in ancestors if n != selected and n in self.units and below(self.units, selected, n)]
        self.rules = conn.execute("SELECT * FROM atlas_grants WHERE user_id=?", (user["id"],)).fetchall() if eligible(user) else []

    def mode(self, key, org):
        return self._grant_mode(key, org) if org == self.selected else None

    def reference_orgs(self, key):
        return [n for n in self.ancestors if self._grant_mode(key, n) in ("read", "edit")]

    def _grant_mode(self, key, org):
        # Subtree grants apply after switching teams, never to the active team's dataset.
        if self.root:
            return "edit"
        modes = {r["mode"] for r in self.rules if r["map_key"] in (key, "all") and
                 (org == r["org_id"] or r["subtree"] and below(self.units, org, r["org_id"]))}
        return next((m for m in ("edit", "read", "self") if m in modes and
                     (m != "self" or key == "talent" and org == self.user["org_unit_id"])), None)

    def ids(self, key, levels=("edit", "read")):
        n = self.selected
        allowed = self.mode(key, n) in levels or (key == "talent" and "self" in levels and self.personal(n))
        return [n] if allowed else []

    def personal(self, org):
        return org == self.selected and org==self.user["org_unit_id"] and any(
            r["mode"]=="self" and r["map_key"]=="talent" and r["org_id"]==org for r in self.rules)

    def require(self, key, org, levels=("edit",)):
        if self.mode(key, org) not in levels:
            raise AppError(403, "不在该地图及组织的授权范围内")
