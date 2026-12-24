"""Exercise account-specific directory and release views on a disposable team tree."""
import os
import sys
import tempfile
from pathlib import Path

from forum_smoke_test import ROOT, login, request_json, start_server


def exercise(app, url):
    with app.connect() as db:
        ids = {row["name"]: row["id"] for row in app.organization_rows(db)}
        uid = db.execute("SELECT id FROM users WHERE username='user'").fetchone()[0]
        db.execute("UPDATE users SET org_unit_id=? WHERE id=?", (ids["WS"], uid))
        app.sync_member_for_user(db, uid)
        salt, password = app.make_hash("demo-member")
        target = db.execute("""INSERT INTO users(username,employee_id,salt,password_hash,display_name,
            role,user_type,org_unit_id,active,created_at) VALUES('rs-sample','RS001',?,?,'RS sample',
            'user',?,?,1,?)""", (salt,password,app.DEFAULT_USER_TYPE_KEY,ids["RS"],app.now_iso()))
        app.sync_member_for_user(db, target.lastrowid)
    member = login(url, "user", "user123")
    admin = login(url, "admin", "admin123")
    account = f"{url}/api/users/{uid}"
    me = url+"/api/me"
    def switch(code):
        member.addheaders = [("X-Team-Org-Path", "ess/mo/"+code)]
        return request_json(member, me)["organization"]
    def grant(*modules):
        body = {"team_reads": [{"org_id":ids["RS"],"module":key} for key in modules]}
        result = request_json(admin, account, "PATCH", body)
        profile = next(u for u in result["users"] if u["id"]==uid)
        assert len(profile["team_reads"])==len(modules)
        assert profile["org_unit_id"]==ids["WS"]

    home = switch("ws")
    assert {t["id"] for t in home["read_teams"]} == set(ids.values()) - {ids["WS"]}
    with app.connect() as db:
        public = {r[0] for r in db.execute("SELECT module_key FROM module_permissions WHERE user_type_key='guest' AND can_view=1")}
        db.execute("UPDATE module_permissions SET can_view=0 WHERE user_type_key=? AND module_key='links'", (app.DEFAULT_USER_TYPE_KEY,))
    assert "links" in public
    assert switch("rs")["selected"]["guest_only"]
    request_json(member, url+"/api/links")
    request_json(member, url+"/api/users", expected=403)
    request_json(member, url+"/api/links","POST", expected=403)
    request_json(member, url+"/api/releases/preset","POST", expected=403)
    grant("members")
    org = switch("rs")
    assert [u["id"] for u in org["accessible"]]==[ids["WS"]]
    assert org["selected"]["read_only"] and set(org["selected"]["read_modules"])==public|{"members"}
    members = request_json(member, url+"/api/members")["members"]
    assert {u["account"] for u in members}=={"rs-sample"}, members
    request_json(member,url+"/api/team-posts","POST",expected=403)
    request_json(member,url+"/api/releases/calendar",expected=403)
    grant("members", "releases")
    assert set(switch("rs")["selected"]["read_modules"])==public|{"members","releases"}
    assert request_json(member,url+"/api/releases/calendar")["team"]=="RS"
    assert switch("ws")["selected"]["id"]==ids["WS"]
    assert {u["account"] for u in request_json(member, url+"/api/members")["members"]}=={"user"}
    grant()
    assert switch("rs")["selected"]["guest_only"]
    request_json(member,url+"/api/releases/calendar",expected=403)
    with app.connect() as db:
        db.execute("UPDATE module_permissions SET can_view=0 WHERE user_type_key='guest' AND module_key='members'")
    assert "members" not in switch("rs")["selected"]["read_modules"]
    request_json(member,url+"/api/members",expected=403)
    assert switch("ws")["selected"]["id"]==ids["WS"]
    request_json(member,url+"/api/members")
    with app.connect() as db:
        db.execute("UPDATE module_permissions SET can_view=1 WHERE user_type_key='guest' AND module_key='members'")
        db.execute("UPDATE module_permissions SET can_view=1 WHERE user_type_key=? AND module_key='links'", (app.DEFAULT_USER_TYPE_KEY,))
    print("member switch: PASS")


def main():
    with tempfile.TemporaryDirectory(prefix="team-loop-reads-") as directory:
        os.environ.update(TEAM_LOOP_DB_PATH=str(Path(directory)/"test.db"),TEAM_LOOP_ENV="gray",
                          TEAM_LOOP_DATA_DIR=directory,TEAM_LOOP_BACKUP_DIR=str(Path(directory)/"backups"))
        sys.path.insert(0, str(ROOT))
        import server as app
        app.init_db()
        server, thread = start_server(app.Handler)
        try:
            exercise(app, "http://127.0.0.1:"+str(server.server_port))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)


if __name__ == "__main__":
    main()
