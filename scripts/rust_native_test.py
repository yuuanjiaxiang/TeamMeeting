"""Exercise native endpoints with the service's Python interpreter disabled."""
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode
import json
import os
import sqlite3
import subprocess
import sys
import tempfile

from rust_contract_test import BINARY, ROOT


def test_settings(call):
    def values(response):
        return {item["key"]: item for item in response["settings"]}

    original = values(call("settings"))["app_brand_name"]["value"]
    call("settings", "PATCH", {"app_brand_name": "rollback", "sso_enabled": "1"}, 400)
    assert values(call("settings"))["app_brand_name"]["value"] == original
    call("settings", "PATCH", {"sso_issuer_url": "https://user:pass@example.org"}, 400)
    call("settings", "PATCH", {"backup_retention_days": "NaN"}, 400)
    secret = "private-test-value"
    response = call("settings", "PATCH", {"settings": {"sso_enabled": "1", "sso_mode": "discovery",
                    "sso_client_id": "local", "sso_client_secret": secret, "sso_issuer_url": "http://localhost:9090"}})
    assert secret not in str(response) and values(response)["sso_client_secret"]["configured"]
    public = call("me")["settings"]
    assert public["sso_ready"] == "1" and "sso_client_secret" not in public
    changed = call("settings", "PATCH", {"sso_enabled": "0", "sso_client_secret": ""})
    assert values(changed)["sso_client_secret"]["configured"] and secret not in str(call("audit-logs"))
    assert call("me")["settings"]["sso_ready"] == "0"
    print("PASS native settings validation, transaction rollback and secret masking")


def test_accounts(call):
    def login(username, password):
        call("login", "POST", {"username": username, "password": password})

    def get_type(result, key):
        return next(t for t in result["types"] if t["key"] == key)

    org = call("me")["user"]["org_unit_id"]
    types = call("user-types")
    assert not any(m["key"] == "team-maps" for m in types["modules"])
    guest = get_type(types, "guest")
    call("user-types/guest", "DELETE", None, 400)
    call("user-types/guest/permissions", "PATCH", {"modules": ["dashboard", "team-maps"]}, 400)
    read_only = get_type(call("user-types/guest/permissions", "PATCH", {"modules": ["members", "dashboard"]}), "guest")
    assert read_only["modules"] == ["members"]
    assert not read_only["permissions"]["members"]["edit"] and not any(read_only["participation"].values())
    call("user-types/guest/permissions", "PATCH", {"permissions": guest["permissions"]})
    created = call("user-types", "POST", {"name": "测试分类", "copy_from": "default"})
    kind = next(t for t in created["types"] if t["name"] == "测试分类")
    assert kind["permissions"] == get_type(types, "default")["permissions"]
    key = kind["key"]
    base = f"user-types/{key}"
    data = {"username": "temporary", "user_type": key, "org_unit_id": org, "password": "test-account-01"}
    call("users", "POST", {**data, "user_type": "guest"}, 400)
    users = call("users", "POST", data)["users"]
    uid = next(u["id"] for u in users if u["username"] == data["username"])
    call("users", "POST", {**data, "username": "temp", "employee_id": "TEMPORARY"}, 400)
    call(f"users/{uid}", "PATCH", {"display_name": "测试成员"})
    call(base, "DELETE", None, 400)
    spec = {"expected_version": kind["version"], "permissions": {"members": {"edit": True}, "team-maps": {"view": True}},
            "participation": {"morning": False}}
    impact = call(base + "/impact", "POST", spec)
    assert impact["affected_count"] == 1 and impact["affected_users"] == ["测试成员"]
    assert impact["changed"] and impact["participation_changed"][0]["scope"] == "morning"
    updated = get_type(call(base + "/permissions", "PATCH", spec), key)
    call(base + "/permissions", "PATCH", spec, 409)
    assert updated["modules"] == ["members"] and updated["permissions"]["members"]["edit"]
    assert "team-maps" not in updated["permissions"]
    assert not updated["participation"]["morning"] and updated["participation"]["members"]
    call("users/bulk-type", "PATCH", {"user_ids": [uid, 98765], "user_type": "default"}, 400)
    assert get_type(call("user-types"), key)["user_count"] == 1
    call("users/bulk-type", "PATCH", {"user_ids": [uid, uid], "user_type": "default"})
    call("users/bulk-org", "PATCH", {"user_ids": [uid], "org_unit_id": org})
    call("users/bulk-suggested-org", "PATCH", {"user_ids": [uid]}, 400)
    call(base, "DELETE")
    call("users/1", "DELETE", None, 400)
    call("users/1", "PATCH", {"role": "user"}, 400)
    grant = call("team-maps/grants", "POST", {"user_id": 2, "org_id": org, "map_key": "business", "mode": "read"})
    call(f"users/{uid}", "PATCH", {"role": "admin"})
    login(data["username"], data["password"])
    call("settings", "PATCH", {"sso_client_id": "blocked"}, 403)
    call("users/1", "PATCH", {"password": "blocked"}, 403)
    call("users/2", "PATCH", {"password": "blocked"}, 403)
    call("users/bulk-delete", "DELETE", {"user_ids": [2]}, 403)
    call("users/bulk-org", "PATCH", {"user_ids": [2], "org_unit_id": org}, 403)
    call("team-maps/grants", expected=403)
    login("admin", "admin123")
    call(f"team-maps/grants/{grant['id']}", "DELETE", {"version": grant["version"]})
    deleted = call("users/bulk-delete", "DELETE", {"user_ids": [uid]})
    assert not any(u["id"] == uid for u in deleted["users"])
    rid = next(x["id"] for x in call("recycle-bin")["items"] if x["entity_type"] == "user" and x["entity_id"] == uid)
    call(f"recycle-bin/{rid}/restore", "POST", {})
    assert any(u["id"] == uid for u in call("users")["users"])
    call(f"users/{uid}", "DELETE")
    call(f"users/{uid}", "DELETE")
    print("PASS native account changes, type versioning, map grant protection and member recovery")


def test_agenda(call):
    def current(day):
        return call(f"meetings?from={day}&to={day}")["meetings"][0]

    def items(day):
        return current(day)["items"]

    name = "质量例会"
    response = call("meeting-topic-types", "POST", {"name": name})
    key = next(t["id"] for t in response["types"] if t["name"] == name)
    call("meeting-topic-types", "POST", {"name": name}, 400)
    option = {"type_id": key, "title": "版本质量复盘", "owner_id": 2, "recurrence_rule": "monthly_week:last",
              "duration_minutes": 45, "default_detail": "核对遗留项", "expected_output": "复盘清单"}
    call("meeting-topic-options", "POST", {**option, "recurrence_rule": "monthly_week:invalid"}, 400)
    call("meeting-topic-options", "POST", {**option, "owner_id": 999}, 400)
    topics = call("meeting-topic-options", "POST", option)
    option_id = next(t["options"][0]["id"] for t in topics["types"] if t["id"] == key)
    option_path = f"meeting-topic-options/{option_id}"
    call(option_path, "PATCH", {"duration_minutes": 30})
    first, second, third = "2028-01-03", "2028-01-10", "2028-01-17"
    mid, nxt, final = [call("meetings", "POST", {"meeting_date": day, "title": name})["meeting_id"]
                       for day in (first, second, third)]
    call(f"meetings/{mid}/topics", "PATCH", {"topic_type_ids": [key]})
    assert current(first)["topic_type_ids"] == [key]
    add = f"meetings/{mid}/items"
    call(add, "POST", {"title": "检查告警", "type_id": key, "owner_id": 1, "due_date": "2028-01-20"})
    item = items(first)[0]["id"]
    item_path = f"meeting-items/{item}"
    call(item_path, "PATCH", {"minutes": "待跟进", "open_issues": "性能回退", "owner_id": 2})
    call(item_path, "PATCH", {"minutes": "应回滚", "owner_id": 99}, 400)
    assert items(first)[0]["minutes"] == "待跟进"
    presets = {"items": [{"option_id": option_id}]}
    call(f"meetings/{mid}/agenda-options", "POST", presets)
    call(f"meetings/{mid}/agenda-options", "POST", presets, 409)
    preset = items(first)[1]
    assert preset["owner_id"] == 2 and preset["duration_minutes"] == 30
    call(add + "/reorder", "POST", {"item_ids": [item, item]}, 400)
    call(add + "/reorder", "POST", {"item_ids": [preset["id"], item]})
    assert items(first)[0]["id"] == preset["id"]
    call(item_path + "/carry-forward", "POST", {})
    call(item_path + "/carry-forward", "POST", {}, 400)
    carried = items(second)[0]
    assert carried["carried_from_id"] == item and carried["due_date"] == "2028-01-20"
    assert not carried["minutes"] and carried["status"] == "todo"
    for _ in range(2):
        call(f"meetings/{nxt}/copy-agenda", "POST", {})
    assert len(items(second)) == 2
    call(f'meeting-items/{carried["id"]}', "DELETE")
    assert len(items(second)) == 1
    call(f"meetings/{final}/items", "POST", {"option_id": option_id})
    assert items(third)[0]["expected_output"] == "复盘清单"
    call(f"meetings/{mid}", "PATCH", {"status": "completed"})
    call(item_path, "PATCH", {"minutes": "禁止覆盖"}, 400)
    call(item_path, "DELETE", None, 400)
    call(add, "POST", {"title": "禁止追加"}, 400)
    for _ in range(2):
        call("meetings/bulk-generate", "POST", {"start_date": first, "weeks": 6, "start_time": "09:00"})
    assert len(items(first)) == 2
    assert not any(x["option_id"] == option_id for x in items("2028-01-24"))
    assert sum(x["option_id"] == option_id for x in items("2028-01-31")) == 1
    years = {y["year"]: y for y in call("archive/years")["years"]}
    assert years["2028"]["types"]["meeting_items"]["count"] > 0
    results = call("archive/search?" + urlencode(dict(year=2028, type="meeting_items", keyword="待跟进")))["results"]
    assert any(r["id"] == item and "待跟进" in r["body"] for r in results), results[:2]
    call("archive/search?year=invalid", expected=400)
    call(option_path, "DELETE")
    call(option_path, "PATCH", {"duration_minutes": 10}, 404)
    call(f"meeting-topic-types/{key}", "DELETE")
    print("PASS native meetings, recurrence, agenda edits, locked records, copy and carry-forward")


def test_process(call):
    call("logout", "POST", {})
    call("login", "POST", {"username": "user", "password": "user123"})
    template = dict(name="提测检查", items=[dict(key="start", title="核对需求"), dict(key="opt", title="整理材料", required=False)])
    created = call("process-templates", "POST", template)["templates"][0]
    key = f'process-templates/{created["id"]}'
    proposal = call(key, "PATCH", {"name": "变更一", "expected_version": 1})
    req = proposal["request_id"]
    assert call(key, "PATCH", {"name": "变更二"})["request_id"] == req
    review = f"process-template-approvals/{req}"
    call(review, "PATCH", {"action": "approve"}, 403)
    instance = call("process-instances", "POST", {"template_id": created["id"]})["instances"][0]
    instance_key = f'process-instances/{instance["id"]}'
    call(instance_key, "PATCH", {"expected_version": 1, "title": "提测阶段"})
    call(instance_key, "PATCH", {"expected_version": 1, "title": "旧版"}, 409)
    call("logout", "POST", {})
    call("login", "POST", {"username": "admin", "password": "admin123"})
    call(key, "PATCH", {"name": "新版检查", "expected_version": 1})
    call(review, "PATCH", {"action": "approve"}, 409)
    assert call("process-template-approvals")["approvals"][0]["stale"]
    call(review, "PATCH", {"action": "reject"})
    call(review, "PATCH", {"action": "approve"}, 404)
    call(key, "DELETE")
    snapshot = call("process-instances?scope=team")["instances"][0]
    assert snapshot["title"] == "提测阶段" and not snapshot["items"][1]["required"]
    call(instance_key, "DELETE")
    assert not call("process-instances?scope=team&status=all")["instances"]
    print("PASS native process snapshots, stale approvals, access controls and cancellation")


def run():
    with tempfile.TemporaryDirectory(prefix="native-contract-") as tmp:
        folder = Path(tmp)
        db = folder / "team.db"
        backups = folder / "backups"
        env = dict(os.environ, TEAM_LOOP_DATA_DIR=tmp, TEAM_LOOP_DB_PATH=str(db), TEAM_LOOP_BACKUP_DIR=str(backups),
                   TEAM_LOOP_PYTHON=str(folder / "disabled"), TEAM_LOOP_ENV="gray", TEAM_LOOP_REQUIRE_HTTPS="0")
        migrate = [BINARY, "--migrate-only"]
        subprocess.run(migrate, cwd=ROOT, env=env, check=True)
        with closing(sqlite3.connect(db)) as conn:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()
            conn.execute("DELETE FROM morning_items")
            conn.commit()
        subprocess.run(migrate, cwd=ROOT, env=env, check=True)
        with closing(sqlite3.connect(db)) as conn:
            assert conn.execute("SELECT count(*) FROM morning_items").fetchone()[0] == 0
        child = subprocess.Popen([BINARY, "--port", "0"], cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE)
        try:
            line = child.stdout.readline()
            assert line.startswith("Team Loop Rust listening on "), line
            port = int(line.rsplit(":", 1)[1])
            cookie = ""

            def call(path, method="GET", data=None, expected=200):
                nonlocal cookie
                with closing(HTTPConnection("127.0.0.1", port, timeout=20)) as http:
                    http.request(method, "/api/" + path, json.dumps(data).encode() if data is not None else None,
                                 {"Cookie": cookie, "Content-Type": "application/json", "Connection": "close"})
                    result = http.getresponse()
                    raw = result.read()
                    assert result.status == expected, (method, path, result.status, raw[:300])
                    assert result.getheader("X-Team-Engine") == "rust", path
                    cookie = (result.getheader("Set-Cookie") or cookie).split(";")[0]
                    if expected == 302:
                        return result.getheader("location")
                    return json.loads(raw)

            call("login", "POST", {"username": "admin", "password": "admin123"})
            for path in ("me", "org-context", "org-units", "users", "users/coordination", "members", "meetings",
                         "meeting-topics", "team-posts?paged=1", "team-moments", "links", "link-categories", "shifts",
                         "machines", "rules", "scores", "thank-you", "dashboards/red-black", "dashboards/shifts",
                         "dashboards/thank-you", "morning-items", "morning-items/month", "morning-items/report",
                         "morning-items/version", "feedback", "admin/feedback", "sessions", "audit-logs", "settings",
                         "releases/calendar", "releases/versions", "backups", "reminders", "recycle-bin"):
                call(path)
            for path in ("team-maps", "team-maps/business", "team-maps/organization", "team-maps/talent", "team-maps/climate",
                         "team-maps/grants"):
                call(path)
            call("does-not-exist", expected=404)
            test_settings(call)
            test_accounts(call)
            test_agenda(call)
            test_process(call)
            goal = dict(kind="goal", org_id=call("team-maps")["selected"], day="2028-01-01", due="2028-08-01",
                        title="完成内部演示", mode="定性目标", stage="进行中", criteria="评审通过")
            entry = call("team-maps/entries", "POST", goal)
            call(f"team-maps/entries/{entry['id']}/history")
            year = call("releases/year?year=2028")
            marker = {"day": "2028-02-29", "label": "转测", "version": "v2", "serial": year["serial"]}
            marked = call("releases/milestone", "POST", marker)
            call("releases/milestone", "POST", marker, 409)
            assert call("releases/year?year=2028")["milestones"][0]["id"] == marked["id"]
            with closing(sqlite3.connect(db)) as conn:
                conn.execute("DROP TABLE rel_version")
                conn.execute("ALTER TABLE rel_node DROP COLUMN follow_test_plan")
                conn.commit()
            recovered = call("releases/year?year=2028")
            assert recovered["serial"] != marked["serial"] and recovered["milestones"][0]["id"] == marked["id"]
            call("releases/milestone", "POST", dict(marker, serial=marked["serial"]), 409)
            print("PASS native live release schema repair and stale serial rejection")
            call("links", "POST", {"title": "Test", "url": "https://example.org/", "machine_scope": "a,b"})
            link = next(x for x in call("links")["links"] if x["title"] == "Test")
            assert link["machine_scope"] == ["a", "b"]
            key = f"links/{link['id']}"
            assert call(key + "/open", expected=302) == "https://example.org/"
            assert call(key, "PATCH", {"invalid": True})["links"][0]["click_count"] == 1
            call(key + "/open", expected=410)
            call(key, "DELETE")
            call(key + "/open", expected=404)
            recover = call("recycle-bin")["items"][0]["id"]
            call(f"recycle-bin/{recover}/restore", "POST", {})
            assert call("links")["links"][0]["id"] == link["id"]
            assert call("reminders/read", "PATCH", {"all": True})["unread"] == 0
            call("members/2", "PATCH", {"title": "测试", "tags": "系统,开发"})
            call("members/2/posts", "POST", {"content": "测试留言"})
            call("scores", "POST", {"user_id": 2, "kind": "red", "points": 3})
            call("thank-you", "POST", {"receiver_id": 2, "evidence": "感谢项目交付支持"})
            call("thank-you", "POST", {"receiver_id": 2, "evidence": "本周重复感谢测试"}, 400)
            report = call("thank-you/insights?from=2020-01-01&to=2040-01-01", expected=400)
            assert report["error"]
            subprocess.run([BINARY, "--thanks-analysis"], cwd=ROOT, env=env, check=True)
            with closing(sqlite3.connect(db)) as conn:
                assert conn.execute("SELECT count(*) FROM thank_you_insights").fetchone()[0] == 2
                monday = conn.execute("SELECT week_start FROM thank_you_votes").fetchone()[0]
            report = call(f"thank-you/insights?from={monday}&to={monday}&receiver_id=2")["reports"][0]
            assert report["thanks"] == 1 and any(w["text"] == "交付" for w in report["words"])
            call("backups", "POST", {})
            call("logout", "POST", {})
            call("login", "POST", {"username": "user", "password": "user123"})
            call("members/1", "PATCH", {"title": "不可修改"}, 403)
            call("members/2", "PATCH", {"user_id": 1}, 403)
            call("members/2", "PATCH", {"title": "本人更新"})
            call("users", expected=403)
            call("user-types", expected=403)
            call("settings", "PATCH", {"app_brand_name": "invalid"}, 403)
            call("users/2", "PATCH", {"role": "admin"}, 403)
            call("admin/feedback", expected=403)
            call("backups", expected=403)
            assert call("dashboards/thank-you?include_details=1")["details"][0]["receiver_id"] == 2
            assert call("dashboards/red-black?include_details=1")["details"][0]["points"] == 3
        finally:
            child.terminate()
            child.wait(timeout=20)
            child.stdout.close()
        # Simulate an older, populated schema and exercise the real legacy migrator.
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("DROP TABLE rel_version")
            conn.commit()
        env["TEAM_LOOP_PYTHON"] = sys.executable
        subprocess.run(migrate, cwd=ROOT, env=env, check=True)
        original = next(backups.glob("weekly_team_before_upgrade_*.db"))
        with closing(sqlite3.connect(original)) as source, closing(sqlite3.connect(db)) as dest:
            assert not source.execute("SELECT 1 FROM sqlite_schema WHERE name='rel_version'").fetchone()
            assert dest.execute("SELECT 1 FROM sqlite_schema WHERE name='rel_version'").fetchone()
            assert dest.execute("SELECT label FROM rel_milestone").fetchone()[0] == "转测"
            assert dest.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        missing = folder / "missing.db"
        command = subprocess.run([BINARY, "--thanks-analysis"], cwd=ROOT, env=dict(env, TEAM_LOOP_DB_PATH=str(missing)), capture_output=True)
        assert command.returncode != 0 and not missing.exists()
        empty = folder / "empty.db"
        empty.touch()
        result = subprocess.run(migrate, cwd=ROOT, env=dict(env, TEAM_LOOP_DB_PATH=str(empty)), capture_output=True)
        assert result.returncode != 0 and not empty.stat().st_size
        print("PASS native bootstrap, restart without re-seeding, native HTTP, legacy migration snapshot and empty DB guard")


if __name__ == "__main__":
    run()
