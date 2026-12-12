"""Exercise the four maps with actual TeamMeeting sessions, organizations and roster records."""
import os
from pathlib import Path
import sys
import tempfile

from forum_smoke_test import start_server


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
    from atlas_contract_checks import exercise
    exercise(app, org, base)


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
