"""Run with Python 3.10+. All credentials, teams, STAR responses and storage are disposable."""
from copy import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from urllib.request import HTTPCookieProcessor

from forum_smoke_test import ROOT, login, request_json, start_server


def feature(number, name_en, stage="设计中", linked=True, **values):
    return dict(sfdsNo=number, name=name_en+" 中文名称", nameEn=name_en, process={"name": stage},
                isLinkedReq=linked, children=[], subSystem="WS、RS", **values)


def sr(number, children=None, stage="测试"):
    return dict(subType="SR", businessNo=number, name="需求 "+number, children=children, pbiId="2807",
                process=stage, requestOwnerUser={"email": "should-never-appear@example.invalid"})


def ar(number):
    return dict(subType="AR", businessNo=number, name="子项 "+number, process="完成", children=None)


def page(rows, number=1, size=10, total=None):
    return dict(pageVo=dict(pageNo=number, pageSize=size, sum=len(rows) if total is None else total), sfdsTree=rows)


def require_error(operation, error):
    try:
        operation()
    except error:
        return
    raise AssertionError("expected failure")


def oauth_scenario(folder, app, httpd, admin, base, route, org):
    from team_loop import star_sfds as client, sfds_worker as timer, star_oauth as tokens
    from urllib.parse import parse_qs

    with tempfile.TemporaryDirectory(prefix="dedicated-star-") as location:
        file = Path(location)/"credential.json"
        endpoint = "https://identity.invalid/oauth/token"
        spec = dict(tokenEndpoint=endpoint, credentialFile=str(file), clientId="rs-task")
        team = dict(pbiId="2799", subSystem="RS", listEndpoint=client.LIST,
                    timeoutSeconds=7, pageSize=30, oauth=spec)
        credential = dict(team=route, token_endpoint=endpoint, client_id="rs-task",
                          refresh_token="fixture-first", client_secret="fixture-secret")
        file.write_text(json.dumps(credential))
        file.chmod(0o600)
        cfg = folder/"test-settings.json"
        def settings(**kwargs):
            cfg.write_text(json.dumps(dict(teams={route:dict(team,**kwargs)})))
            return timer.load_settings(cfg)
        for patch_values in (dict(pageSize=0), dict(timeoutSeconds=90), dict(cookieNames=["SSO"]),
                             dict(oauth=dict(spec,tokenEndpoint="http://identity.invalid/token")),
                             dict(oauth=dict(spec,credentialFile=str(folder/"secret")))):
            require_error(lambda:settings(**patch_values), ValueError)
        httpd.sfds_worker = worker = timer.Worker(*settings())
        url = base+"/api/module-admins"
        admin.addheaders = [("X-Team-Org-Path", route)]
        refresh_url = base+"/api/releases/sfds"
        request_json(admin, refresh_url, "POST", {}, 409)
        listing = request_json(admin, url)
        assert "credential" not in json.dumps(listing) and "fixture" not in json.dumps(listing)
        task, = listing["integrations"]
        assert task["org_id"] == org and not task["enabled"] and task["mode"] == "OAuth"
        grant = dict(org_id=org, enabled=True, revision=task["revision"])
        request_json(admin, url+"/star", "POST", dict(grant, revision="stale"), 409)
        normal = login(base, "user", "user123")
        request_json(normal, url+"/star", "POST", grant, 403)
        with patch.object(tokens, "HTTPSConnection") as auth, patch.object(client, "HTTPSConnection") as star:
            worker.sync(route)
            assert not auth.called and not star.called
            request_json(admin, url+"/star", "POST", grant)
            assert worker.wake.is_set()
            assert request_json(admin, refresh_url, "POST", {})["refresh"]["busy"]
            oauth = auth.return_value
            reply = oauth.getresponse.return_value
            reply.status = 200
            reply.read.return_value = json.dumps(dict(access_token="fixture-access", token_type="Bearer",
                                                      refresh_token="fixture-rotated", expires_in=300)).encode()
            service = star.return_value
            response = service.getresponse.return_value
            response.status = 200
            response.read.side_effect = [json.dumps(dict(code=200, data=data)).encode() for data in
                                          (page([feature("S77","FeaAuth")], size=30), [sr("SR77")])]
            worker.sync(route)
            auth.assert_called_once_with("identity.invalid", None, timeout=7)
            assert oauth.request.call_args.args == ("POST","/oauth/token")
            form = parse_qs(oauth.request.call_args.kwargs["body"])
            assert form == {"grant_type":["refresh_token"],"refresh_token":["fixture-first"]}
            assert json.loads(file.read_text())["refresh_token"] == "fixture-rotated"
            assert os.name != "posix" or file.stat().st_mode & 0o077 == 0
            assert service.request.call_count == 2
            assert json.loads(service.request.call_args_list[0].kwargs["body"])["sfdsQueryCondition"]["pageSize"] == 30
            for call in service.request.call_args_list:
                headers = call.kwargs["headers"]
                assert headers["Authorization"] == "Bearer fixture-access" and "Cookie" not in headers
            request_json(admin, url+"/star", "POST", dict(grant,enabled=False))
            worker.sync(route)
            assert oauth.request.call_count == 1
            request_json(admin, url+"/star", "POST", grant)
            worker.teams[route]["pbiId"] = "2800"
            request_json(admin, refresh_url, "POST", {}, 409)
            worker.sync(route)
            assert oauth.request.call_count == 1
            worker.teams[route]["pbiId"] = "2799"
            reply.status = 400
            reply.read.return_value = b'{"error":"invalid_grant","error_description":"fixture-private"}'
            require_error(lambda: worker.sync(route),client.SyncError)
            assert "fixture-rotated" in oauth.request.call_args.kwargs["body"]
            worker.sync(route)
            assert oauth.request.call_count == 2 and service.request.call_count == 2
            listing = request_json(admin, url)
            assert not listing["integrations"][0]["enabled"]
            assert "fixture" not in json.dumps(listing)
            with app.connect() as db:
                assert "fixture-" not in str(list(db.iterdump()))
        del httpd.sfds_worker
    print("PASS dedicated OAuth, root approval, scope binding, rotation, revocation, expiry, redaction")



def exercise(folder, app, httpd):
    from team_loop import star_sfds as client, release_sfds as store, sfds_worker as timer
    from team_loop.release_import import Importer, preset_rows, feed_rows
    route = "ess/mo/rs"
    cfg = {"pbiId": "2799", "subSystem": "RS", "cookieNames": ["SSO_TEST"]}
    worker = timer.Worker(1800, {route: cfg})
    assert not timer.start()
    assert timer.load_settings(ROOT/"config/sfds.example.json")[0] == 1800

    def many(path, body):
        if path == client.RELATION:
            return []  # a list query was sent to the wrong endpoint
        c = body["sfdsQueryCondition"]
        index = c["pageNo"]
        assert c["pageSize"] == (10 if index == 1 else 5)
        return page([feature(f"S{i}", f"Fea{i}", linked=False)
                     for i in range((index-1)*5, min(index*5, 62))], index, 5, 62)
    docs, counts = client.collect(cfg, {}, many)
    assert len(docs) == 62 and counts["pages"] == 13 and counts["fetched"] == 0
    alternate = {client.LIST: page([feature("S0","FeaZero")]), client.RELATION: [sr("SR0")]}
    def reversed_endpoints(path, body):
        if path == client.RELATION and "sfdsQueryCondition" in body:
            raise client.ShapeError("wrong path")
        return alternate[path]
    docs, counts = client.collect(cfg, {}, reversed_endpoints)
    assert docs["S0"]["requirements"][0]["businessNo"] == "SR0" and counts["endpoint"] == client.LIST
    require_error(lambda: client.collect(cfg, {}, lambda *a: page([feature("S1","Fea")], 1, 1, 2)), client.SyncError)
    require_error(lambda: client.collect(cfg, {}, lambda *a: {}), client.SyncError)
    require_error(lambda: client.requirements([dict(children=None,subType="SR")]), client.ShapeError)
    assert len(client.requirements([ar("AR0"), ar("AR0")])) == 1
    # A real request is never made. Test that credentials cannot follow a redirect.
    with patch.object(client, "HTTPSConnection") as https:
        conn = https.return_value
        response = conn.getresponse.return_value
        response.status = 302
        require_error(lambda: client.post(client.RELATION, {}, "SSO_TEST=fake"), client.SyncError)
        assert conn.request.call_count == 1
        response.status = 200
        response.read.return_value = b'{"code":200,"data":[]}'
        assert client.post(client.LIST, {"sfdsNo":"S1"}, "SSO_TEST=fake") == []
        method, path = conn.request.call_args.args
        assert (method, path) == ("POST", client.ROOT + client.LIST)
        assert conn.request.call_args.kwargs["headers"]["Cookie"] == "SSO_TEST=fake"
        assert json.loads(conn.request.call_args.kwargs["body"]) == {"sfdsNo":"S1"}
        response.read.return_value = b'{"code":403,"message":"secret"}'
        require_error(lambda: client.post(client.RELATION, {}, "SSO_TEST=fake"), client.SyncError)
    print("PASS pagination, endpoint validation, HTTPS POST, typed SR/AR, login expiry")

    with app.connect() as db:
        units = {u["path"]:u for u in app.organization_rows(db)}
        org = units[route]["id"]
        other = units["ess/mo/ws"]["id"]
        def preset(version, child):
            return dict(version=version, feature=child, time="2026-12-24 14:00")
        version = "Product V1.FeaAlpha.01"
        for org_id in (org, other):
            report = Importer(db, org_id, True).run(preset_rows([
                preset("V1", False), preset(version, True), preset("FeaAlphaExtra", True),
                preset("Product V1.FeaAlpha.01-RS.Build20261222000500", True),
                preset("V2", False), preset(version, True), preset("FeaDuplicated", True)]))
            assert not report["invalid"], report
        manual = dict(number="SR2", title="人工标题", progress="保留", source="研发",
                      feature=version, revision=version, trunk="主干", node="V1",
                      verification="已验证", verifiedAt="V1", strategy="UT", evidence="https://example.invalid")
        assert not Importer(db, org, True).run(feed_rows({"sr":[manual]}))["invalid"]
        db.execute("UPDATE users SET auth_source='oauth2' WHERE username='admin'")
    base = f"http://127.0.0.1:{httpd.server_port}"
    admin = login(base, "admin", "admin123")
    admin.addheaders = [("X-Team-Org-Path", route)]
    # A real session carrying a synthetic shared-domain cookie wakes the timer before
    # visiting the releases page. Neither the session token nor other cookies are sent.
    httpd.sfds_worker = worker
    request_json(admin, base+"/api/me")
    assert not worker.sessions
    request_json(admin, base+"/api/releases/sfds", "POST", {}, 409)
    jar = next(h.cookiejar for h in admin.handlers if isinstance(h, HTTPCookieProcessor))
    session_cookie = next(c for c in jar if c.name == "weekly_session")
    for name, value in [("OTHER", "unrelated"), ("SSO_TEST", "fake")]:
        shared = copy(session_cookie)
        shared.name, shared.value = name, value
        jar.set_cookie(shared)
    request_json(admin, base+"/api/me")
    assert worker.wake.is_set() and worker.sessions[route][2] == "SSO_TEST=fake"
    del httpd.sfds_worker
    print("PASS SSO session activates sync on /api/me with only explicitly shared cookies")

    def get(path):
        return request_json(admin, base + "/api/releases/" + path)

    data = [feature("S11","FeaAlpha", description="<p>SR999</p>"), feature("S22","FeaHistory","完成"),
            feature("S33","FeaDuplicated",linked=False), feature("S44","FeaDuplicated",linked=False)]
    data[1]["children"] = [feature("S55","FeaChild","已完成"), data[0].copy()]
    data.append(dict(feature("S66","FeaOut"), subSystem="WS"))
    by_number = {"S11":[sr("SR1",[ar("AR1"),ar("AR2"),ar("AR3")]),sr("SR2",[ar("AR4")])],
                 "S22":[sr("SR3")], "S55":[sr("SR4")]}
    calls = []
    def mock(endpoint, body, cookie):
        assert cookie == "SSO_TEST=fake"
        if endpoint == client.RELATION:
            assert body == {"sfdsQueryCondition":dict(pageNo=1, pageSize=10, pbiId="2799", subSystem="RS")}
            return page(data)
        assert endpoint == client.LIST and set(body) == {"sfdsNo"}
        calls.append(body["sfdsNo"])
        return by_number[body["sfdsNo"]]

    secret = folder/"dedicated.secret"
    secret.write_text("weekly_session=local")
    require_error(lambda: timer.read_secret(secret), client.SyncError)
    secret.write_text("SSO_TEST=fake\n")
    scheduled = timer.Worker(1800, {route:dict(pbiId="2799",subSystem="RS",cookieFile=str(secret))})
    with patch.object(client, "post", side_effect=mock):
        scheduled.sync(route)
        assert calls == ["S11","S22","S55"], calls
        snapshot = get("sfds")
        assert len(snapshot["items"]) == 5 and not snapshot["sync"]["error"]
        assert "should-never-appear" not in json.dumps(snapshot) and "SR999" not in json.dumps(snapshot)
        assert not any(x["versions"] for x in snapshot["items"] if x["nameEn"]=="FeaDuplicated")
        pairs = get("search?q=S11")["matches"]
        assert len(pairs)==2 and {r["rev"] for r in pairs} == {version}, pairs
        assert len(get("search?q=SR1")["matches"]) == 2
        for r in pairs:
            detail = get("trace?id="+str(r["route"]))
            assert len(detail["links"]) == 2
            items = detail["sfds"][0]["requirements"]
            assert [len(rec["children"]) for rec in items] == [3,1] and items[0]["pbiId"]=="2807"
            sr2 = next(x for x in detail["links"] if x["number"]=="SR2")
            assert sr2["title"] == "人工标题" and sr2["progress"]=="保留"
            assert sr2["verification"] == ("已验证" if r["version"]=="V1" else None)
        admin.addheaders = [("X-Team-Org-Path","ess/mo/ws")]
        assert get("sfds")["items"] == [] and get("search?q=SR1")["matches"] == []
        admin.addheaders = [("X-Team-Org-Path",route)]
        calls.clear()
        with patch.object(store, "reconcile") as reconcile:
            scheduled.sync(route)
            reconcile.assert_not_called()
        assert calls == ["S11"] and get("sfds")["serial"] == snapshot["serial"]
        print("PASS historical import, nested children, multiple SRs/ARs, independent targets, team scoping, idempotence")

        # A valid change removes only the untouched automatic association. The
        # manual link on V1 remains with its verification results.
        original = by_number["S11"]
        by_number["S11"] = [sr("SR5")]
        scheduled.sync(route)
        left = get("search?q=SR2")["matches"]
        assert len(left) == 1 and left[0]["version"] == "V1"
        assert not get("search?q=SR1")["matches"] and len(get("search?q=SR5")["matches"]) == 2
        by_number["S11"] = original
        scheduled.sync(route)
        assert not get("search?q=SR5")["matches"] and len(get("search?q=SR1")["matches"]) == 2
        print("PASS changed SR list withdraws only untouched automatic links")

        data[0]["process"]["name"] = "完成"
        by_number["S11"][0]["process"] = "完成"
        calls.clear()
        scheduled.sync(route)
        assert calls == ["S11"]
        calls.clear()
        app.init_db()  # completion survives restart
        scheduled.sync(route)
        assert not calls and get("sfds")["sync"]["stats"]["skipped"]==3
        data[0]["process"]["name"] = "测试"
        scheduled.sync(route)
        assert calls == ["S11"]
        data[0]["process"]["name"] = "已完成"
        saved_reqs = by_number["S11"]
        by_number["S11"] = []
        scheduled.sync(route)
        assert get("sfds")["sync"]["stats"]["pending"]==1
        assert len(get("search?q=SR1")["matches"])==2
        by_number["S11"] = saved_reqs
        scheduled.sync(route)
        assert get("sfds")["sync"]["stats"]["pending"]==0
        stale = get("sfds")
        report = request_json(admin, base+"/api/releases/preset", "POST",
                              {"serial":stale["serial"],"rows":[preset("V3",False),preset("FeaHistory",True)]})
        assert get("search?q=SR3")["matches"][0]["rev"]=="FeaHistory"
        del data[1]
        scheduled.sync(route)
        assert get("sfds")["serial"]==report["serial"] and len(get("sfds")["items"])==5
        print("PASS last refresh, completion, restart, reopening, pending retry, delayed version, historical retention")

    with patch.object(client, "post", side_effect=OSError("SSO_TEST=never-log-this")):
        require_error(lambda: scheduled.sync(route), client.SyncError)
        failed = get("sfds")
        assert "never-log" not in json.dumps(failed) and failed["sync"]["error"] and len(failed["items"]) == 5

    # Exercise the same live queue as the timer, using only disposable service responses.
    refresh_url = base+"/api/releases/sfds"
    httpd.sfds_worker = scheduled
    admin.addheaders = [("X-Team-Org-Path", "ess/mo/ws")]
    request_json(admin, refresh_url, "POST", {}, 409)
    admin.addheaders = [("X-Team-Org-Path", route)]
    request_json(admin, refresh_url, "POST", {"subSystem": "WS"}, 400)
    assert not scheduled.next_run
    scheduled.next_run[route] = time.monotonic()+1800
    started, finish = threading.Event(), threading.Event()
    data[0]["process"]["name"] = "测试"
    by_number["S11"] = [sr("SR88", [ar("AR88")]), sr("SR2")]
    calls.clear()

    def held(endpoint, body, cookie):
        started.set()
        assert finish.wait(5)
        return mock(endpoint, body, cookie)

    def wait_for_sync():
        deadline = time.monotonic() + 5
        while get("sfds?status=1")["refresh"]["busy"]:
            assert time.monotonic() < deadline
            time.sleep(.03)

    scheduled.thread.start()
    try:
        with patch.object(client, "post", side_effect=held):
            assert request_json(admin, refresh_url, "POST", {})["refresh"]["busy"]
            assert started.wait(3)
            status = get("sfds?status=1")
            assert "items" not in status and status["refresh"]["busy"]
            assert request_json(admin, refresh_url, "POST", {})["refresh"]["busy"]
            finish.set()
            wait_for_sync()
            snapshot = get("sfds")
            assert calls == ["S11"] and not snapshot["sync"]["error"]
            doc = next(d for d in snapshot["items"] if d["sfdsNo"]=="S11")
            assert doc["requirements"][0]["children"][0]["businessNo"]=="AR88"
            assert len(get("search?q=SR88")["matches"])==2
        with patch.object(client, "post", side_effect=OSError("private")):
            request_json(admin, refresh_url, "POST", {})
            wait_for_sync()
            failed = get("sfds")
            assert failed["sync"]["error"] and "private" not in str(failed)
            assert failed["items"] == snapshot["items"] and failed["serial"] == snapshot["serial"]
        with app.connect() as db:
            assert db.execute("SELECT 1 FROM audit_logs WHERE action='releases.sfds.refresh'").fetchone()
    finally:
        finish.set()
        scheduled.close()
        del httpd.sfds_worker
    print("PASS team-scoped refresh, coalescing, SR/AR changes, worker errors and audit trail")

    with app.connect() as db:
        user = dict(db.execute("SELECT * FROM users WHERE username='admin'").fetchone())
        sid = db.execute("SELECT max(id) FROM auth_sessions WHERE user_id=?", (user["id"],)).fetchone()[0]
        worker.offer(db, units[route], user, sid, "weekly_session=local; OTHER=secret; SSO_TEST=fake")
        assert worker.sessions[route][2] == "SSO_TEST=fake"
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert not db.execute("SELECT 1 FROM audit_logs WHERE metadata LIKE '%SSO_TEST%'").fetchone()
    with patch.object(client, "post", side_effect=mock):
        worker.sync(route)
        request_json(admin, base+"/api/logout", "POST", {})
        require_error(lambda: worker.sync(route), client.SyncError)
        assert not worker.sessions
    oauth_scenario(folder, app, httpd, login(base, "admin", "admin123"), base, route, org)
    event = threading.Event()
    ticks = []
    fast = timer.Worker(.03, {route:cfg})
    def ping(target):
        ticks.append(target)
        if len(ticks) >= 2:
            event.set()
    fast.sync = ping
    fast.thread.start()
    assert event.wait(1)
    fast.close()
    assert ticks == [route,route] and not fast.thread.is_alive()
    print("PASS failed sync rollback, cookie allowlist, logout, timer and clean shutdown")


def main():
    with tempfile.TemporaryDirectory(prefix="sfds-timer-") as temp:
        os.environ.pop("TEAM_LOOP_SFDS_CONFIG", None)
        os.environ.update(TEAM_LOOP_DATA_DIR=temp,TEAM_LOOP_DB_PATH=str(Path(temp)/"test.db"),
                          TEAM_LOOP_BACKUP_DIR=str(Path(temp)/"backups"),TEAM_LOOP_ENV="gray")
        sys.path.insert(0, str(ROOT))
        import server as app
        app.init_db()
        httpd, thread = start_server(app.Handler)
        try:
            exercise(Path(temp),app,httpd)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(5)


if __name__ == "__main__":
    main()
