"""Exercise the four maps with actual TeamMeeting sessions, organizations and roster records."""
import http.cookiejar
import os
from pathlib import Path
import sys
import tempfile
from urllib.request import HTTPCookieProcessor, build_opener

from forum_smoke_test import start_server
from organization_scope_smoke_test import expect_http_status, request_json


def prepare(app):
    app.init_db()
    with app.connect() as conn:
        org = {row["name"]: row for row in app.organization_rows(conn)}
        for key, label, actions in (("maps-pl", "地图填报", (1, 1, 1, 1)), ("maps-view", "地图讲评", (1, 0, 0, 0)),
                                     ("maps-excluded", "不进入成员名单", (1, 0, 0, 0))):
            conn.execute("INSERT INTO user_types(key,name,description,created_at,include_in_members) VALUES(?,?,?,?,?)",
                         (key, label, "", app.now_iso(), key != "maps-excluded"))
            conn.execute("INSERT INTO module_permissions(user_type_key,module_key,can_view,can_create,can_edit,can_delete,updated_at) VALUES(?,'team-maps',?,?,?,?,?)",
                         (key, *actions, app.now_iso()))
        for key in ("WS", "RS"):
            conn.execute("UPDATE org_units SET visibility_mode='unit' WHERE id=?", (org[key]["id"],))
        for username, unit, kind in (("pl", "WS", "maps-pl"), ("reviewer", "MO", "maps-view"),
                                     ("peer", "RS", "maps-pl"), ("excluded", "WS", "maps-excluded")):
            salt, signature = app.make_hash("maps-test-password")
            uid = conn.execute("""INSERT INTO users(username,employee_id,salt,password_hash,display_name,role,user_type,org_unit_id,created_at)
                VALUES(?,?,?,?,?,'user',?,?,?)""", (username, username, salt, signature, username, kind, org[unit]["id"], app.now_iso())).lastrowid
            app.sync_member_for_user(conn, uid)
        conn.execute("UPDATE module_permissions SET can_view=1 WHERE user_type_key='guest' AND module_key='team-maps'")
    app.init_db()
    return org


def verify(app, org, base):
    def login(name, password="maps-test-password"):
        opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        request_json(opener, base, "/api/login", "POST", {"username": name, "password": password})
        return opener

    admin, pl, reviewer, peer = login("admin", "admin123"), login("pl"), login("reviewer"), login("peer")
    guest = build_opener()
    route = "/api/team-maps"

    def call(opener, suffix="", unit="WS", method="GET", payload=None):
        return request_json(opener, base, route + suffix, method, payload, org[unit]["path"])

    def deny(opener, status, suffix="", unit="WS", method="GET", payload=None):
        expect_http_status(opener, base, route + suffix, status, method, payload, org[unit]["path"])

    def write(suffix, **payload):
        return call(pl, suffix, method="PATCH", payload={"team_id": org["WS"]["id"], **payload})

    ws, rs = call(pl), call(peer, unit="RS")
    assert ws["summary"]["counts"]["members"] == 1
    assert [p["name"] for p in ws["members"]] == ["pl"]
    assert [p["name"] for p in call(admin, unit="WS")["members"]] == ["pl"]
    assert [p["name"] for p in call(reviewer, unit="MO")["members"]] == ["reviewer"]
    assert len(ws["summary"]["checklist"]) == 20
    person, foreign = ws["members"][0]["id"], rs["members"][0]["id"]
    deny(guest, 401)
    deny(pl, 403, unit="RS")
    deny(reviewer, 403, "/documents/business", method="PATCH", payload={"team_id": org["WS"]["id"], "data": {}})
    deny(pl, 403, "/documents/business", method="PATCH", payload={"team_id": org["RS"]["id"], "data": {}})
    deny(pl, 400, f"/people/{foreign}", method="PATCH", payload={"team_id": org["WS"]["id"], "data": {}})
    deny(login("user", "user123"), 403, unit="ESS")
    assert {unit["team"]["name"] for unit in call(pl, "/compare")["teams"]} == {"WS"}
    visible = {unit["team"]["name"] for unit in call(reviewer, "/compare", unit="MO")["teams"]}
    assert {"MO", "WS", "RS"} <= visible and "ESS" not in visible
    assert len(call(admin, "/compare", unit="ESS")["teams"]) == len(org)

    business = dict(vision={"statement": "稳定交付"}, mission={"audience": "整机项目", "d1": "需求", "d2": "开发", "d3": "验证", "d4": "交付"},
                    scope={"work": "控制软件", "boundary": "机台硬件"}, strategy={"focus": "整机验证", "tradeoff": "暂缓重写"},
                    gaps=[{"topic": "回归耗时", "target": "1 小时", "actual": "3 小时"}],
                    goals=[{"name": f"目标 {i}", "metric": "用时", "target": "1 小时"} for i in range(1, 4)],
                    challenges=[{"name": f"挑战 {i}", "impact": "联调延迟"} for i in range(1, 4)])
    result = write("/documents/business", data=business)
    assert result["summary"]["progress"]["business"] == 100
    assert result["summary"]["counts"]["goals"] == 3
    assert call(peer, unit="RS")["documents"] == {}
    organization = write("/documents/organization", data={
        "capabilities": [{"name": "验证能力", "challenge": "T1"}],
        "meetings": [{"rhythm": "每周", "topic": "看回归结果", "owner": person}],
    })
    assert organization["documents"]["organization"]["capabilities"][0]["challenge"] == "T1"
    profile = write(f"/people/{person}", data={"risk": "high", "matrix": {"编码实现": "green"}, "radar": {"技术深度": 4}})
    assert profile["summary"]["counts"]["high_risk"] == profile["summary"]["counts"]["matrix"] == 1
    assert profile["members"][0]["profile"]["radar"]["技术深度"] == 4
    write("/documents/talent", data={"plans": [{"member": person, "capability": "K1", "plan": "回归", "acceptance": "通过两条用例"}]})
    climate = write("/documents/climate", data={"checks": [{"rating": "red", "evidence": "复盘没有形成计划"}]})
    assert climate["summary"]["counts"]["climate_red"] == 1
    diagnosis = write("/documents/diagnosis", data={"answers": {"1": "差不多，正常，还行", "3": "本季度聚焦联调问题收敛并关闭回归缺口"}})
    assert diagnosis["summary"]["answered"] == [3]
    assert write("/documents/checklist", data={"A1": {"status": "done", "note": "确认了交付对象"}, "A2": {"status": "done", "note": ""}})["summary"]["counts"]["simple_done"] == 1
    action = {"team_id": org["WS"]["id"], "map_key": "business", "content": "补充回归", "member_id": person,
              "status": "todo", "due_date": "2030-01-15", "acceptance": "两条用例通过", "link_key": "T1"}
    deny(pl, 400, "/actions", method="POST", payload={**action, "member_id": foreign})
    action_row = call(pl, "/actions", method="POST", payload=action)["initiatives"][0]
    aid = action_row["id"]
    assert write(f"/actions/{aid}", status="risk")["summary"]["counts"]["risk"] == 1
    assert write(f"/actions/{aid}", status="done")["summary"]["counts"]["done"] == 1
    deny(peer, 404, f"/actions/{aid}", unit="RS", method="PATCH", payload={"team_id": org["RS"]["id"], "status": "done"})
    review = {"team_id": org["WS"]["id"], "keep": "继续运行周回归", "stop": "停止重复手工记录", "start": "增加自动校验",
              "start_action_id": aid, "goals": {"G1": "green"}}
    deny(pl, 400, "/reviews", method="POST", payload={**review, "start": ""})
    history = call(pl, "/reviews", method="POST", payload=review)["reviews"][0]
    assert history["score_snapshot"]["dimensions"]["iteration"] == 15
    snapshot_score = history["score_snapshot"]["score"]
    write("/documents/business", data={"vision": {"statement": "更新愿景"}})

    # Membership is resolved at read time. The existing member profile follows a reassigned account.
    with app.connect() as conn:
        conn.execute("UPDATE users SET org_unit_id=? WHERE username='pl'", (org["RS"]["id"],))
    assert call(pl, unit="RS")["summary"]["counts"]["members"] == 2
    assert call(admin, unit="WS")["summary"]["counts"]["members"] == 0
    assert call(admin, unit="WS")["reviews"][0]["score_snapshot"]["score"] == snapshot_score
    assert next(p for p in call(peer, unit="RS")["members"] if p["id"] == person)["profile"]["risk"] == "high"
    deny(pl, 403, unit="WS")
    deleted = call(admin, f"/actions/{aid}", method="DELETE", payload={"team_id": org["WS"]["id"]})
    assert deleted["initiatives"] == [] and deleted["reviews"][0]["score_snapshot"]["score"] == snapshot_score
    with app.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM members WHERE id=?", (person,)).fetchone()[0] == 1
        assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    print("Four maps PASS: existing accounts and roster, team scope, roles, map/people projections, actions and score snapshots")


def main():
    with tempfile.TemporaryDirectory(prefix="team-maps-") as directory:
        os.environ.update(TEAM_LOOP_DATA_DIR=directory, TEAM_LOOP_DB_PATH=str(Path(directory)/"maps.db"),
                          TEAM_LOOP_BACKUP_DIR=str(Path(directory)/"backups"), TEAM_LOOP_ENV="gray")
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import server as app
        org = prepare(app)
        server, thread = start_server(app.Handler)
        try:
            verify(app, org, f"http://127.0.0.1:{server.server_port}")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)


if __name__ == "__main__":
    main()
