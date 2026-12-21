"""Regression for expired restore sources and incomplete-but-readable databases."""
import argparse
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
from contextlib import closing
from urllib.request import build_opener

from forum_smoke_test import login, request_json, ROOT
from rust_contract_test import RustServer


def run(python=False):
    with tempfile.TemporaryDirectory(prefix="rust-backup-") as folder:
        data = Path(folder)
        db_path, backups = data / "test.db", data / "backups"
        os.environ.update(TEAM_LOOP_DATA_DIR=folder, TEAM_LOOP_BACKUP_DIR=str(backups),
                          TEAM_LOOP_DB_PATH=str(db_path), TEAM_LOOP_ENV="gray")
        sys.path.insert(0, str(ROOT))
        import server as app
        app.init_db()
        with app.connect() as db:
            org = db.execute("SELECT org_unit_id FROM users WHERE id=1").fetchone()[0]
            db.execute("INSERT INTO rel_milestone(org,day,time,label,version,note) VALUES(?,'2026-07-01','','转测','V1','')", (org,))
            db.execute("INSERT INTO atlas_entries(kind,org_id,day,payload,author_id,updated_at) VALUES('goal',?,'2026-07-01','{}',1,'2026-07-01')", (org,))
            db.execute("INSERT INTO team_moments(org_unit_id,title,story,category,event_date,created_by,created_at,updated_at) VALUES(?,'test','test','team','2026-07-01',1,'2026-07-01','2026-07-01')", (org,))
            db.execute("INSERT INTO team_moment_images(moment_id,filename,mime_type,image_data,sort_order,created_at) VALUES(1,'sample.png','image/png',zeroblob(4194304),0,'2026-07-01')")
        app.ensure_daily_backup()
        old = next(backups.glob("weekly_team_auto*.db"))
        with app.connect() as db:
            db.execute("UPDATE backups SET created_at='2020-01-01T00:00:00'")
            db.execute("DELETE FROM rel_milestone")
            db.execute("DELETE FROM atlas_entries")
            db.execute("DELETE FROM team_moment_images")
        server_type = ThreadingHTTPServer if python else RustServer
        server = server_type(("127.0.0.1", 0), app.Handler)
        if python:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            admin = login(base, "admin", "admin123")
            user = login(base, "user", "user123")
            for session, allowed in [(admin, True), (user, False)]:
                rights = request_json(session, base + "/api/me")["permissions"]
                assert rights["canRestoreBackups"] is allowed
                assert rights["canDownloadBackups"] is allowed
            url = base + "/api/backups"
            request_json(build_opener(), url, expected=401)
            request_json(user, url + "/restore", "POST", {"filename":old.name},403)
            request_json(admin, url + "/restore", "POST", {"filename":"../test.db"},400)
            request_json(admin, url + "/restore", "POST", {"filename":"missing.db"},404)
            assert not (backups / "missing.db").exists()
            if os.name == "posix":
                os.link(db_path, backups / "alias.db")
                request_json(admin, url + "/restore", "POST", {"filename": "alias.db"}, 404)
                (backups / "alias.db").unlink()
            fresh = request_json(admin, url, "POST", {})["backup"]
            assert old.stat().st_size > 0
            assert request_json(admin, url + "/verify", "POST", fresh)["ok"]
            for sql in ["DROP TABLE atlas_versions", "DROP TABLE rel_milestone",
                        "ALTER TABLE rel_node DROP COLUMN follow_test_plan",
                        "UPDATE rel_milestone SET org=999999"]:
                bad = backups / "incomplete.db"
                with closing(sqlite3.connect(old)) as src, closing(sqlite3.connect(bad)) as dest:
                    src.backup(dest)
                    dest.execute("PRAGMA foreign_keys=OFF")
                    dest.execute(sql)
                    if sql == "DROP TABLE atlas_versions":
                        dest.execute("CREATE VIEW atlas_versions AS SELECT * FROM users")
                    dest.commit()
                assert not request_json(admin, url + "/verify", "POST", {"filename":bad.name})["ok"]
                request_json(admin, url + "/restore", "POST", {"filename":bad.name},400)
                with app.connect() as db:
                    assert db.execute("SELECT count(*) FROM rel_milestone").fetchone()[0] == 0
            before = old.read_bytes()
            with admin.open(url + "/download?file=" + old.name) as response:
                assert response.read() == before
            result = request_json(admin, url + "/restore", "POST", {"filename":old.name})
            assert before == old.read_bytes()
            assert any(row["filename"] == result["pre_restore"]["filename"] for row in result["backups"])
            with closing(sqlite3.connect(backups / result["pre_restore"]["filename"])) as snap:
                assert snap.execute("SELECT count(*) FROM atlas_entries").fetchone()[0] == 0
            with app.connect() as db:
                assert db.execute("SELECT count(*) FROM atlas_entries").fetchone()[0] == 1
                assert db.execute("SELECT count(*) FROM rel_milestone").fetchone()[0] == 1
                assert db.execute("SELECT length(image_data) FROM team_moment_images").fetchone()[0] == 4194304
                assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                assert not db.execute("PRAGMA foreign_key_check").fetchall()
            request_json(admin, url, expected=401)
            admin = login(base, "admin", "admin123")
            assert request_json(admin, url)["backups"]
            print("PASS protected download, expired source, isolated restore, rejection of incomplete copies, sessions, images and foreign keys")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", action="store_true", help="exercise the Python rollback server")
    run(parser.parse_args().python)
