"""Account-scoped four-map API, deliberately independent of role/module grants."""
import json

from ..atlas_access import Access, MAPS, eligible, is_root, session_access
from ..atlas_records import KINDS, members, num, pick, save, unpack, visible_record
from ..atlas_views import outline, public_org, view
from ..common import AppError, connect, now_iso, read_json
from ..database import organization_rows, write_audit

SAFE_USER = "id,username,display_name,role,active,user_type,classification_pending,org_unit_id"


def require_root(conn, user):
    if not is_root(conn,user):
        raise AppError(403,"只有根管理员可以执行此操作")


def grant_list(conn, a):
    return {"grants":[dict(r) for r in conn.execute("SELECT * FROM atlas_grants ORDER BY user_id,org_id,map_key")],
            "users":[dict(r) for r in conn.execute("""SELECT id,username,display_name,org_unit_id,active FROM users
                WHERE (active=1 AND classification_pending=0 AND user_type!='guest' OR id IN
                (SELECT user_id FROM atlas_grants)) AND id!=? ORDER BY display_name,username""",(a.user["id"],))],
            "orgs":[public_org(o) for o in a.units.values()]}


def set_grant(conn,a,b):
    uid, org = num(b.get("user_id")), num(b.get("org_id"))
    user = conn.execute(f"SELECT {SAFE_USER} FROM users WHERE id=?",(uid,)).fetchone()
    if not user or not eligible(dict(user)) or uid==a.user["id"] or org not in a.units:
        raise AppError(400,"请选择已分类的有效账号和团队，根账号不需要授权")
    key = pick(b.get("map_key"), (*MAPS,"all"))
    mode = pick(b.get("mode"), ("read","edit","self"))
    tree = b.get("subtree",False)
    if type(tree) not in (bool,int) or tree not in (0,1):
        raise AppError(400,"组织范围无效")
    if mode=="self" and (key!="talent" or org!=user["org_unit_id"] or tree):
        raise AppError(400,"本人填报只能授权人才地图和账号直属团队，不含下级")
    old = conn.execute("SELECT * FROM atlas_grants WHERE user_id=? AND org_id=? AND map_key=?", (uid,org,key)).fetchone()
    version = num(b.get("version",0),"版本",True)
    if (old["version"] if old else 0)!=version:
        raise AppError(409,"授权已变化，请重新打开白名单")
    if old:
        conn.execute("UPDATE atlas_grants SET mode=?,subtree=?,updated_at=?,version=version+1 WHERE id=?",
                     (mode,int(tree),now_iso(),old["id"]))
        gid = old["id"]
    else:
        gid = conn.execute("""INSERT INTO atlas_grants(user_id,org_id,map_key,mode,subtree,granted_by,updated_at)
                    VALUES(?,?,?,?,?,?,?)""",(uid,org,key,mode,int(tree),a.user["id"],now_iso())).lastrowid
    write_audit(conn,a.user,"atlas.grant","atlas_grant",gid,"更新地图授权",
                dict(target=uid,org=org,map=key,mode=mode,subtree=bool(tree)))
    return dict(id=gid,version=version+1)


class TeamMapsHandlerMixin:
    def require_atlas_root(self):
        user = self.current_user()
        with connect() as conn:
            require_root(conn,user)
        return user

    def route_team_maps(self,method,parts,query):
        actor = self.current_user()
        body = {}
        if method!="GET":
            try:
                if not 0 <= int(self.headers.get("Content-Length") or 0) <= 32768:
                    raise AppError(413,"请求过大")
                body = read_json(self)
                if not isinstance(body,dict):
                    raise ValueError
            except (ValueError,UnicodeError):
                raise AppError(400,"无效的请求内容") from None
        with connect() as conn:
            conn.execute("BEGIN" if method=="GET" else "BEGIN IMMEDIATE")
            row = conn.execute(f"SELECT {SAFE_USER} FROM users WHERE id=?",(actor["id"],)).fetchone()
            user = dict(row) if row else None
            if not session_access(conn,user)[1]:
                raise AppError(403,"此账号未获得四张地图授权")
            ctx = self.organization_context(conn,user,browse=False)
            team = ctx["selected"]
            requested = (self.headers.get("X-Team-Org-Path") or "").strip().strip("/").lower().removeprefix("org/")
            if not team or requested and team["path"].lower()!=requested:
                raise AppError(403,"无权访问所选团队")
            params = {k:v[0] for k,v in query.items() if v}
            # Legacy scope=tree requests must not restore cross-team aggregation.
            pick(params.get("scope","self"),("tree","self"))
            accessible = {u["id"] for u in ctx["accessible"]}
            ancestors = [n for n in ctx["ancestor_ids"] if n in accessible]
            a = Access(conn,user,organization_rows(conn),team["id"],ancestors=ancestors)
            if parts and parts[0]=="grants":
                require_root(conn,user)
                if method=="GET" and len(parts)==1:
                    return grant_list(conn,a)
                if method=="POST" and len(parts)==1:
                    return set_grant(conn,a,body)
                if method=="DELETE" and len(parts)==2:
                    gid = num(parts[1])
                    r = conn.execute("SELECT * FROM atlas_grants WHERE id=?",(gid,)).fetchone()
                    if not r or r["version"]!=num(body.get("version")):
                        raise AppError(409,"授权已变化，请重新打开白名单")
                    conn.execute("DELETE FROM atlas_grants WHERE id=?",(gid,))
                    write_audit(conn,user,"atlas.revoke","atlas_grant",gid,"撤销地图授权",
                                dict(target=r["user_id"],org=r["org_id"],map=r["map_key"]))
                    return {"revoked":True}
            if not parts and method=="GET":
                return outline(a)
            if len(parts)==1 and parts[0] in MAPS and method=="GET":
                return {**outline(a), **view(conn,a,parts[0],params)}
            if parts==["entries"] and method=="POST":
                return save(conn,a,body)
            if len(parts)==2 and parts[0]=="entries" and method=="PATCH":
                return save(conn,a,body,num(parts[1]))
            if len(parts)==3 and parts[0]=="entries" and parts[2]=="history" and method=="GET":
                eid = num(parts[1])
                row = conn.execute("SELECT * FROM atlas_entries WHERE id=?",(eid,)).fetchone()
                if not row or not visible_record(unpack(row), user["id"]):
                    raise AppError(404,"记录不存在")
                key, org = KINDS[row["kind"]], row["org_id"]
                a.require(key,org,("edit","read","self"))
                if a.mode(key,org)=="self" and not any(m["id"]==row["member_id"] and m["user_id"]==user["id"] for m in members(conn,[org])):
                    raise AppError(403,"仅本人可见")
                versions = (json.loads(r[0]) for r in conn.execute("""SELECT snapshot FROM atlas_versions
                        WHERE entry_id=? ORDER BY version DESC""",(eid,)))
                return {"versions":[r for r in versions if visible_record(r,user["id"])]}
            raise AppError(404,"四张地图接口不存在")
