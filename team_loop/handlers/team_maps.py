"""Four maps workspace. Existing identities and organization scope are authoritative."""
import datetime as dt
import re

from ..common import AppError, connect, now_iso, read_json
from ..database import write_audit
from ..team_maps import (
    ACTIONS, CLIMATE, MAPS, PRIORITIES, STATES, calculate, clean_map, clean_profile,
    clean_text, decode, encode, member_value, object_value, option, quarter_today, schema,
)


class TeamMapsHandlerMixin:
    def route_team_maps(self, method, parts):
        user = self.current_user()
        action = {"GET": "view", "POST": "create", "PATCH": "edit", "DELETE": "delete"}.get(method)
        if action is None:
            raise AppError(405, "不支持此操作")
        self.require_module(user, "team-maps", action)
        body = {} if method == "GET" else self.team_maps_body()
        with connect() as conn:
            if method != "GET":
                conn.execute("BEGIN IMMEDIATE")
            context = self.organization_context(conn, user)
            team = context["selected"]
            requested = (self.headers.get("X-Team-Org-Path") or "").strip().strip("/").lower()
            if requested.startswith("org/"):
                requested = requested[4:]
            if not team or (requested and requested != team["path"].strip("/").lower()):
                raise AppError(403, "当前账号无权访问该团队")
            team_id = team["id"]
            if method == "GET" and parts == ["compare"]:
                accessible = context["accessible"]
                values = self.team_maps_data(conn, [item["id"] for item in accessible])
                teams = []
                for item in accessible:
                    bundle = values[item["id"]]
                    business = bundle["documents"].get("business", {})
                    member_ratings = {rating: sum(list(p["profile"].get("matrix", {}).values()).count(rating)
                                                   for p in bundle["members"]) for rating in ("green", "yellow", "red")}
                    teams.append(dict(team=item, summary=bundle["summary"], ratings=member_ratings,
                                      positioning=business.get("mission", {}).get("audience", ""),
                                      goals=business.get("goals", []), challenges=business.get("challenges", []),
                                      risk_people=[dict(id=p["id"], name=p["name"], title=p["title"])
                                                   for p in bundle["members"] if p["profile"].get("risk") == "high"],
                                      action_states={status: sum(a["status"] == status for a in bundle["initiatives"])
                                                     for status in STATES}))
                return {"teams": sorted(teams, key=lambda row: (-row["summary"]["score"], row["team"]["id"]))}
            if method == "GET" and not parts:
                return {"team": team, "schema": schema(), **self.team_maps_data(conn, [team_id])[team_id]}
            if method != "GET" and body.get("team_id") != team_id:
                raise AppError(403, "请在当前团队页面提交")
            if len(parts) == 2 and parts[0] == "documents" and method == "PATCH":
                self.team_maps_save_document(conn, team_id, user, parts[1], object_value(body.get("data")))
            elif len(parts) == 2 and parts[0] == "people" and method == "PATCH":
                self.team_maps_save_profile(conn, team_id, user, self.team_maps_id(parts[1]), object_value(body.get("data")))
            elif parts == ["actions"] and method == "POST":
                self.team_maps_save_action(conn, team_id, user, body)
            elif len(parts) == 2 and parts[0] in ("actions", "reviews") and method == "DELETE":
                self.team_maps_delete(conn, team_id, user, parts[0], self.team_maps_id(parts[1]))
            elif len(parts) == 2 and parts[0] == "actions" and method == "PATCH":
                self.team_maps_save_action(conn, team_id, user, body, self.team_maps_id(parts[1]))
            elif parts == ["reviews"] and method == "POST":
                self.team_maps_save_review(conn, team_id, user, body)
            else:
                raise AppError(404, "四张地图接口不存在")
            return {"team": team, **self.team_maps_data(conn, [team_id])[team_id]}

    def team_maps_body(self):
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 <= size <= 512 * 1024:
                raise AppError(413, "内容超过 512 KiB")
            return object_value(read_json(self))
        except (ValueError, UnicodeError):
            raise AppError(400, "请求数据无法读取") from None

    @staticmethod
    def team_maps_id(value):
        if not re.fullmatch(r"[1-9][0-9]{0,17}", value):
            raise AppError(404, "记录不存在")
        return int(value)

    @staticmethod
    def team_maps_members(conn, team_ids):
        marks = ",".join("?" for _ in team_ids)
        return conn.execute(f"""
            SELECT m.id, m.user_id, m.name, COALESCE(m.title,'') AS title,
                   COALESCE(m.responsibilities,'') AS responsibilities, u.org_unit_id, p.payload
            FROM members m JOIN users u ON u.id=m.user_id
            LEFT JOIN user_types t ON t.key=u.user_type
            LEFT JOIN team_map_people p ON p.member_id=m.id
            WHERE m.active=1 AND u.active=1 AND COALESCE(t.include_in_members,1)=1
              AND u.org_unit_id IN ({marks})
            ORDER BY CASE WHEN m.sort_order=0 THEN m.id ELSE m.sort_order END, m.id
        """, team_ids).fetchall()

    def team_maps_data(self, conn, team_ids):
        bundles = {key: dict(documents={}, updated={}, members=[], initiatives=[], reviews=[]) for key in team_ids}
        if not team_ids:
            return bundles
        marks = ",".join("?" for _ in team_ids)
        for row in conn.execute(f"""
            SELECT d.*, u.display_name AS editor FROM team_map_documents d
            LEFT JOIN users u ON u.id=d.updated_by WHERE d.org_id IN ({marks})
        """, team_ids):
            bundle = bundles[row["org_id"]]
            bundle["documents"][row["section"]] = decode(row["payload"])
            bundle["updated"][row["section"]] = dict(at=row["updated_at"], by=row["editor"])
        for row in self.team_maps_members(conn, team_ids):
            member = dict(row)
            member["profile"] = decode(member.pop("payload"))
            bundles[row["org_unit_id"]]["members"].append(member)
        for row in conn.execute(f"""
            SELECT id, org_id, map_key, content, member_id, owner_name, due_date, priority, status, acceptance,
                   link_key, updated_at FROM team_map_actions WHERE org_id IN ({marks}) AND deleted_at IS NULL
            ORDER BY id DESC
        """, team_ids):
            bundles[row["org_id"]]["initiatives"].append(dict(row))
        for row in conn.execute(f"""
            SELECT id, org_id, period, payload, start_action_id, score_snapshot, created_at
            FROM team_map_reviews WHERE org_id IN ({marks}) AND deleted_at IS NULL ORDER BY period DESC,id DESC
        """, team_ids):
            record = dict(row)
            record["data"] = decode(record.pop("payload"))
            record["score_snapshot"] = decode(record["score_snapshot"])
            bundles[row["org_id"]]["reviews"].append(record)
        for bundle in bundles.values():
            bundle["summary"] = calculate(bundle["documents"], bundle["members"], bundle["initiatives"], bundle["reviews"])
        return bundles

    def team_maps_log(self, conn, user, org_id, verb, entity_id=None, section=None):
        write_audit(conn, user, "team_maps." + verb, "team_maps", entity_id, "四张地图",
                    {"org_id": org_id, "section": section}, self.client_address[0])

    def team_maps_save_document(self, conn, org_id, user, section, data):
        if section in MAPS:
            roster = {row["id"] for row in self.team_maps_members(conn, [org_id])}
            old = conn.execute("SELECT payload FROM team_map_documents WHERE org_id=? AND section=?", (org_id, section)).fetchone()
            cleaned = clean_map(section, data, roster, decode(old[0]) if old else {})
        elif section == "diagnosis":
            answers = object_value(data.get("answers", {}))
            cleaned = {"answers": {str(i): clean_text(answers.get(str(i), ""), 4000) for i in range(1, 13)}}
        elif section == "checklist":
            cleaned = {}
            for key, _, _ in ACTIONS:
                row = object_value(data.get(key, {}))
                status = option(row.get("status", "todo"), {"todo", "doing", "done"})
                cleaned[key] = dict(status=status, note=clean_text(row.get("note", ""), 2000))
        else:
            raise AppError(404, "地图不存在")
        conn.execute("""
            INSERT INTO team_map_documents(org_id,section,payload,updated_by,updated_at) VALUES(?,?,?,?,?)
            ON CONFLICT(org_id,section) DO UPDATE SET payload=excluded.payload,
                updated_by=excluded.updated_by, updated_at=excluded.updated_at
        """, (org_id, section, encode(cleaned), user["id"], now_iso()))
        self.team_maps_log(conn, user, org_id, "document.save", section=section)

    def team_maps_save_profile(self, conn, org_id, user, member_id, data):
        roster = {row["id"] for row in self.team_maps_members(conn, [org_id])}
        member_value(member_id, roster, required=True)
        conn.execute("""
            INSERT INTO team_map_people(member_id,payload,updated_by,updated_at) VALUES(?,?,?,?)
            ON CONFLICT(member_id) DO UPDATE SET payload=excluded.payload,
                updated_by=excluded.updated_by, updated_at=excluded.updated_at
        """, (member_id, encode(clean_profile(data)), user["id"], now_iso()))
        self.team_maps_log(conn, user, org_id, "profile.save", member_id)

    def team_maps_save_action(self, conn, org_id, user, data, key=None):
        previous = {}
        if key is not None:
            row = conn.execute("SELECT * FROM team_map_actions WHERE org_id=? AND id=? AND deleted_at IS NULL", (org_id, key)).fetchone()
            if not row:
                raise AppError(404, "当前团队的举措不存在")
            previous = dict(row)
        values = {**previous, **data}
        roster = {p["id"]: p["name"] for p in self.team_maps_members(conn, [org_id])}
        owner = member_value(values.get("member_id"), set(roster) | {previous.get("member_id")})
        name = roster.get(owner, previous.get("owner_name", "")) if owner is not None else ""
        content = clean_text(values.get("content", ""), 400)
        if not content:
            raise AppError(400, "请填写举措内容")
        due = clean_text(values.get("due_date", ""), 10)
        if due:
            try:
                if dt.date.fromisoformat(due).isoformat() != due:
                    raise ValueError()
            except ValueError:
                raise AppError(400, "截止日期不正确") from None
        link = clean_text(values.get("link_key", ""), 30)
        links = {""} | {f"T{i}" for i in range(1, 4)} | {f"K{i}" for i in range(1, 4)}
        links |= {f"C{i}" for i in range(1, len(CLIMATE) + 1)} | {f"M{i}" for i in roster}
        if link not in links and link != previous.get("link_key"):
            raise AppError(400, "关联项不属于当前团队")
        record = (option(values.get("map_key"), MAPS), content, owner, name, due,
                  option(values.get("priority", "normal"), PRIORITIES), option(values.get("status", "todo"), STATES),
                  clean_text(values.get("acceptance", ""), 2000), link, now_iso())
        if key is None:
            key = conn.execute("""
                INSERT INTO team_map_actions(map_key,content,member_id,owner_name,due_date,priority,status,acceptance,
                                             link_key,updated_at,org_id,created_by)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """, (*record, org_id, user["id"])).lastrowid
        else:
            conn.execute("""
                UPDATE team_map_actions SET map_key=?,content=?,member_id=?,owner_name=?,due_date=?,priority=?,
                    status=?,acceptance=?,link_key=?,updated_at=? WHERE id=? AND org_id=?
            """, (*record, key, org_id))
        self.team_maps_log(conn, user, org_id, "action.save", key)

    def team_maps_save_review(self, conn, org_id, user, body):
        period = clean_text(body.get("period", quarter_today()), 7)
        if not re.fullmatch(r"20\d\d Q[1-4]", period) or period > quarter_today():
            raise AppError(400, "复盘周期须为已开始的季度，如 2026 Q4")
        data = {key: clean_text(body.get(key, ""), 2500) for key in
                ("challenges", "capability", "people_risk", "climate", "keep", "stop", "start")}
        if not all(data[k] for k in ("keep", "stop", "start")):
            raise AppError(400, "请各填写一项保留、停止和新增")
        goals = object_value(body.get("goals", {}))
        data["goals"] = {key: option(goals.get(key, ""), {"", "green", "yellow", "red"}) for key in ("G1", "G2", "G3")}
        start_action = body.get("start_action_id")
        if start_action is not None and (type(start_action) is not int or not conn.execute(
            "SELECT 1 FROM team_map_actions WHERE id=? AND org_id=? AND deleted_at IS NULL", (start_action, org_id)
        ).fetchone()):
            raise AppError(400, "请选择当前团队的举措")
        bundle = self.team_maps_data(conn, [org_id])[org_id]
        bundle["reviews"].append(dict(period=period, start_action_id=start_action))
        snapshot = calculate(bundle["documents"], bundle["members"], bundle["initiatives"], bundle["reviews"])
        snapshot = {key: snapshot[key] for key in ("score", "level", "dimensions", "counts")}
        snapshot["goals"] = bundle["documents"].get("business", {}).get("goals", [])
        key = conn.execute("""
            INSERT INTO team_map_reviews(org_id,period,payload,start_action_id,score_snapshot,created_at,created_by)
            VALUES(?,?,?,?,?,?,?)
        """, (org_id, period, encode(data), start_action, encode(snapshot), now_iso(), user["id"])).lastrowid
        self.team_maps_log(conn, user, org_id, "review.create", key)

    def team_maps_delete(self, conn, org_id, user, kind, key):
        table = "team_map_actions" if kind == "actions" else "team_map_reviews"
        cursor = conn.execute(f"UPDATE {table} SET deleted_at=? WHERE id=? AND org_id=? AND deleted_at IS NULL",
                              (now_iso(), key, org_id))
        if not cursor.rowcount:
            raise AppError(404, "当前团队的记录不存在")
        self.team_maps_log(conn, user, org_id, f"{kind}.delete", key)
