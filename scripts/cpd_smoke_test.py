"""Run against isolated Team Loop; optionally exercise the matching CPD sidecar."""
import datetime as dt
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler

from forum_smoke_test import start_server, login, request_json


def sample(source, status="failed", revision=1, run="0123456789abcdef"):
    now = int(time.time()) - 300
    stages = {}
    for key in ("word", "develop", "release", "package", "deploy", "it"):
        failed = int(key in ("release", "deploy"))
        n = 1 + (failed if status == "done" else 0)
        if key == "it" and status == "failed":
            n = 0
        stages[key] = dict(attempts=n, done=n-failed, failed=failed,
                           samples=n, ms=n*4000, known=0, tokens=0)
    return dict(version=1, source=source, profile=1, run=run, directory=run, revision=revision, started=now, updated=now,
                status=status, stage="release" if status == "done" else "deploy", stages=stages)


def main():
    with tempfile.TemporaryDirectory(prefix="cpd-test-") as folder:
        os.environ.update(TEAM_LOOP_DB_PATH=str(Path(folder) / "test.db"), TEAM_LOOP_DATA_DIR=folder,
                          TEAM_LOOP_BACKUP_DIR=str(Path(folder) / "backups"), TEAM_LOOP_ENV="gray")
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import server as app
        app.init_db()
        app.init_db()
        with app.connect() as conn:
            units = {r["name"]: r for r in app.organization_rows(conn)}
            conn.execute("UPDATE users SET org_unit_id=? WHERE username='user'", (units["RS"]["id"],))
        server, thread = start_server(app.Handler)
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            admin = login(base, "admin", "admin123")
            member = login(base, "user", "user123")
            guest = build_opener(ProxyHandler({}))
            ingest = base + "/api/cpd/snapshots"
            sources = base + "/api/cpd/sources"
            view = base + "/api/cpd/summary"
            start = (dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date() - dt.timedelta(days=1)).isoformat()
            page = view + "?from=" + start
            def select(opener, team):
                opener.addheaders = [("X-Team-Org-Path", units[team]["path"])]
            select(admin, "RS")
            setup = dict(action="create", name="line-1", org=units["RS"]["id"])
            info = request_json(admin, sources, "POST", setup)
            request_json(admin, sources, "POST", setup, 409)
            request_json(member, view, expected=403)
            request_json(guest, view, expected=403)
            request_json(guest, ingest, "POST", {}, 401)
            with app.connect() as conn:
                conn.execute("UPDATE module_permissions SET can_view=1 WHERE module_key='cpd' AND user_type_key=?",
                             (app.DEFAULT_USER_TYPE_KEY,))
            request_json(member, sources, "POST", setup, 403)
            sender = build_opener(ProxyHandler({}))
            sender.addheaders = [("Authorization", "Bearer " + info["token"]), ("X-Team-Org-Path", units["WS"]["path"])]
            failed = sample(info["source"])
            request_json(sender, ingest, "POST", dict(failed, source="a"*16), 403)
            request_json(sender, ingest, "POST", dict(failed, prompt="secret"), 400)
            request_json(sender, ingest, "POST", dict(failed, revision=True), 400)
            request_json(sender, ingest, "POST", dict(failed, status="done"), 400)
            assert request_json(sender, ingest, "POST", failed)["changed"]
            assert not request_json(sender, ingest, "POST", failed)["changed"]
            select(member, "WS")
            result = request_json(member, page)
            assert result["team"] == "RS" and result["totals"]["failed"] == 1 and "sources" not in result
            assert result["signals"][0]["title"] == "部署" and len(result["signals"]) == 1
            assert result["stages"][-1]["fail_pct"] is None
            assert not request_json(admin, view + "?from=2020-01-01&to=2020-01-01")["totals"]
            request_json(admin, view + "?from=invalid", expected=400)
            recovered = sample(info["source"], "done", 2)
            assert request_json(sender, ingest, "POST", recovered)["changed"]
            assert not request_json(sender, ingest, "POST", failed)["changed"]
            assert request_json(member, page)["totals"]["recovered"] == 1
            select(admin, "WS")
            assert not request_json(admin, page + "&scope=tree")["totals"]
            select(admin, "MO")
            assert not request_json(admin, page)["totals"]
            assert request_json(admin, page + "&scope=tree")["totals"]["runs"] == 1
            request_json(admin, sources, "POST", dict(action="disable", org=units["MO"]["id"], source=info["source"]), 404)
            select(admin, "RS")
            if len(sys.argv) > 1:
                sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
                from teammeeting_reporter import cycle
                from workflow_runtime import Workflow
                config = {**info, "url": ingest, "profiles": [9]}
                run = Path(folder) / "workflows/9/fedcba9876543210"
                state = Workflow.fresh()
                node = state["stages"]["word"]
                node.update(status="done", prompt="PRIVATE", attempts=[dict(started=failed["started"], ended=failed["updated"]+2,
                                                                          status="done", tokens=123)])
                Workflow.store(run, state)
                from workflow import save
                save(run.parent / "current.json", {"run": run.name})
                assert cycle(Path(folder), config)["sent"] == 1
                assert cycle(Path(folder), config)["sent"] == 0
                result = request_json(admin, page)
                assert result["totals"]["runs"] == 2 and result["issues"][0]["status"] == "review"
                assert result["stages"][0]["tokens"] == 123 and "PRIVATE" not in json.dumps(result)
            request_json(admin, sources, "POST", dict(action="rotate", org=setup["org"], source=info["source"]))
            request_json(sender, ingest, "POST", failed, 403)
            request_json(admin, sources, "POST", dict(action="disable", org=setup["org"], source=info["source"]))
            assert not request_json(admin, page)["sources"][0]["enabled"]
            with app.connect() as conn:
                assert not conn.execute("PRAGMA foreign_key_check").fetchall()
                assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                assert info["token"] not in str(list(map(tuple, conn.execute("SELECT * FROM audit_logs"))))
            print("CPD: auth, routing, team isolation, idempotency, recovery, rollups and rotation OK")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)


if __name__ == "__main__":
    main()
