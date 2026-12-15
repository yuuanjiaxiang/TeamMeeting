"""Check the release UI's HTTP contract against an isolated Team Loop database."""
import base64
import os
import sys
import tempfile
from pathlib import Path

from forum_smoke_test import ROOT, start_server, login, request_json


def exercise(base):
    from team_loop.release_excel import workbook, ROUTES
    from team_loop.release_example import example
    admin = login(base, "admin", "admin123")
    reader = login(base, "user", "user123")

    def call(path, data=None, expected=200, who=admin):
        method = "GET" if data is None else ("POST" if path in ("preview", "apply") else "PATCH")
        return request_json(who, base+"/api/releases/"+path, method, data, expected)

    def apply(payload):
        preview = call("preview", payload)
        assert not preview["invalid"], preview
        return call("apply", dict(payload, token=preview["token"]))

    sample = call("template?sample=1")
    preview = call("preview", sample)
    assert not preview["invalid"] and preview["created"] > 48, preview
    assert not call("calendar")["nodes"]
    call("preview", {"feed": {"sr": []}}, 403, reader)
    call("apply", dict(sample, token=preview["token"]))
    call("apply", dict(sample, token=preview["token"]), 409)
    assert apply(sample)["unchanged"] == preview["created"]
    cal = call("calendar", who=reader)
    assert len(cal["nodes"]) == 48
    b = next(n for n in cal["nodes"] if n["trunk"] == "B" and n["code"] == "N11")
    assert (b["actual"], b["planned"]) == (1, 2)
    path = "package?id="+str(b["id"])+"&scope="
    assert [x["code"] for x in call(path+"actual")["items"]] == ["F-207"]
    route = call(path+"missing")["items"][0]
    assert route["code"] == "F-101" and route["merged"]
    assert len(call("search?q=DI-108")["matches"]) == 3
    assert len(call("search?q=SR-1024")["matches"]) == 2
    pending = next(m for m in call("search?q=F-101")["matches"] if m["rev"] == "D01")
    assert call("trace?feature="+str(pending["feature"]))["feature"]["code"] == "F-101"
    trace = "trace?id="+str(route["id"])
    details = call(trace)
    assert details["feature"]["source"] == "N10" and details["revisions"] == ["D01", "D02"]
    sr = details["links"][0]
    assert sr["verification"] == "未验证"
    other = next(x for x in details["targets"] if x["trunk"] == "A")
    assert call("trace?id="+str(other["id"]))["links"][0]["verification"] == "已验证"
    change = dict(serial=cal["serial"], id=sr["id"], delivery="已交付", verification="未验证",
                  strategy="UT+IT", verified_node="", evidence="")
    call("sr", change, 400)
    confirm = dict(id=route["id"], serial=cal["serial"], confirmed=True)
    call("route", confirm, 403, reader)
    new = call("route", confirm)
    call("route", confirm, 409)
    assert call(trace)["links"][0]["delivery"] == "未交付"
    assert len(call(path+"actual")["items"]) == 2
    call("sr", dict(change, serial=new["serial"]))
    assert call(trace)["links"][0]["verification"] == "未验证"
    assert call("trace?id="+str(other["id"]))["links"][0]["delivery"] == "未交付"
    feed = {"feed": {"sr": [{"source": "研发", "number": "SR-1024", "title": "更新需求", "progress": ""}],
                     "issues": [{"source": "DTS", "number": "DI-108", "progress": "已解决"}]}}
    assert apply(feed)["updated"] == 2 and apply(feed)["unchanged"] == 2
    assert len(call("search?q=DI-108")["matches"]) == 3
    assert call(trace)["links"][0]["progress"] == "已开发"
    serial = call("calendar")["serial"]
    call("strategy", {"serial": serial, "name": "集成回放"})
    update = dict(change, serial=serial+1, verification="已验证", verified_node="N11", strategy="UT+集成回放")
    call("sr", update)
    result = call(trace)["links"][0]
    assert result["verification"] == "已验证" and result["delivery"] == "已交付"
    assert result["strategy"] == "UT+集成回放" and result["verified_node"] == "N11"
    call("route", dict(confirm, serial=serial+2, confirmed=False), 400)
    bad = example()
    bad[ROUTES][0][3] = "N19"
    bad[ROUTES].append(bad[ROUTES][1])
    errors = call("preview", {"file": base64.b64encode(workbook(bad)).decode()})
    assert not errors["token"] and errors["errors"][0][:3] == [ROUTES, 2, "目标节点"], errors
    assert any(err[:3] == [ROUTES, 5, "目标节点"] for err in errors["errors"])
    admin.addheaders = [("X-Team-Org-Path", "ess/mo")]
    assert not call("calendar")["nodes"]
    call(trace, expected=404)
    call(path+"actual", expected=404)
    scaled = {"file": base64.b64encode(workbook(example(scale=True))).decode()}
    result = apply(scaled)
    assert result["created"] > 7500
    assert apply(scaled)["unchanged"] == result["created"]
    nodes = call("calendar")["nodes"]
    b = next(n for n in nodes if n["trunk"] == "B" and n["code"] == "N11")
    assert (len(nodes), b["planned"], b["actual"], b["missing"]) == (48, 64, 59, 5)
    assert len(call(f"package?id={b['id']}&page=6")["items"]) == 4
    print("release smoke: PASS")


def main():
    with tempfile.TemporaryDirectory(prefix="releases-") as directory:
        os.environ.update(TEAM_LOOP_DATA_DIR=directory, TEAM_LOOP_DB_PATH=str(Path(directory)/"releases.db"),
                          TEAM_LOOP_BACKUP_DIR=str(Path(directory)/"backups"), TEAM_LOOP_ENV="gray")
        sys.path.insert(0, str(ROOT))
        import server as app
        app.init_db()
        server, thread = start_server(app.Handler)
        try:
            exercise(f"http://127.0.0.1:{server.server_port}")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)


if __name__ == "__main__":
    main()
