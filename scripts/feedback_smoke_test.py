"""Exercise feedback storage and ownership using an isolated database."""
import os
import sys
import tempfile
from pathlib import Path
from urllib.request import build_opener
from forum_smoke_test import start_server, login, request_json


def main():
    with tempfile.TemporaryDirectory(prefix="team-loop-feedback-") as directory:
        os.environ.update(TEAM_LOOP_DATA_DIR=directory,
                          TEAM_LOOP_DB_PATH=str(Path(directory) / "test.db"),
                          TEAM_LOOP_BACKUP_DIR=str(Path(directory) / "backups"),
                          TEAM_LOOP_ENV="gray")
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import server as app
        app.init_db()
        app.init_db()
        server, thread = start_server(app.Handler)
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            user = login(base, "user", "user123")
            admin = login(base, "admin", "admin123")
            url = base + "/api/feedback"
            request_json(build_opener(), url, expected=401)
            item = request_json(user, url, "POST", {
                "title": "Preview issue", "details": "Image should fit", "page": "/org/ess"})
            assert request_json(user, url)["items"][0]["id"] == item["id"]
            assert request_json(admin, url)["items"] == []
            request_json(user, url, "POST", {"title": "x" * 101, "details": "x"}, 400)
            request_json(user, url, "POST", {"title": "", "details": "x"}, 400)
            assert len(request_json(user, url)["items"]) == 1
            inbox = base + "/api/admin/feedback"
            request_json(build_opener(), inbox, expected=401)
            request_json(user, inbox, expected=403)
            request_json(admin, url, "POST", {"title":"Second","details":"Admin issue"})
            result = request_json(admin, inbox + "?q=Image")
            assert result["total"] == 1 and result["items"][0]["username"] == "user"
            assert result["items"][0]["page"] == "/org/ess"
            assert request_json(admin, inbox)["total"] == 2
            assert len(request_json(user, url)["items"]) == 1
            print("feedback smoke test passed")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    main()
