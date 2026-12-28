"""Check the release UI's HTTP contract against an isolated Team Loop database."""
import base64
from concurrent.futures import ThreadPoolExecutor
import io
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from forum_smoke_test import ROOT, start_server, login, request_json


def exercise(base, app):
    from team_loop.release_excel import workbook, read_workbook, PLAN, NODES, ROUTES, TICKETS, FEATURES
    from team_loop.release_example import example
    admin = login(base, "admin", "admin123")
    reader = login(base, "user", "user123")

    def call(path, data=None, expected=200, who=admin, method=None):
        if not method:
            method = "GET" if data is None else ("POST" if path in ("preview", "apply", "preset", "fork", "target") else "PATCH")
        try:
            return request_json(who, base+"/api/releases/"+path, method, data, expected)
        except ConnectionResetError:
            # Windows may reset after the server rejects a request before reading its body.
            if expected != 403 or sys.platform != "win32":
                raise
            return request_json(who, base+"/api/releases/"+path, method, data, expected)

    def apply(payload):
        preview = call("preview", payload)
        assert not preview["invalid"], preview
        return call("apply", dict(payload, token=preview["token"]))

    def book(data, *, legacy=False):
        return {"file": base64.b64encode(workbook(data, legacy_plan=legacy)).decode()}

    def simple_file(data, columns):
        # Simulate a hand-built Sheet1 without styles or optional trailing columns.
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(workbook(data))) as source, zipfile.ZipFile(out, "w") as dest:
            for name in source.namelist():
                raw = source.read(name)
                if name == "xl/workbook.xml":
                    raw = raw.replace(next(iter(data)).encode(), b"Sheet1")
                elif name == "xl/worksheets/sheet1.xml":
                    sheet = ET.fromstring(raw)
                    header = sheet.find(".//{*}row")
                    del header[columns:]
                    for row, values in zip(sheet.findall(".//{*}row")[1:], next(iter(data.values()))):
                        row[0].attrib.pop("s")
                        row[0].find(".//{*}t").text = values[0]
                    raw = ET.tostring(sheet, encoding="utf-8")
                dest.writestr(name, raw)
        return {"file": base64.b64encode(out.getvalue()).decode()}

    # Simulate a database restored from before version management existed, while
    # the service is already running. Exercise concurrent cold reads before any import.
    with app.connect() as db:
        for table in ("version", "milestone", "pair", "link", "ticket", "route", "revision", "feature", "node", "trunk", "strategy"):
            db.execute("DROP TABLE rel_"+table)
    with ThreadPoolExecutor(max_workers=4) as pool:
        calendars = list(pool.map(lambda _: call("calendar", who=reader), range(4)))
    assert all(c["serial"] == 0 and c["trunks"] == c["nodes"] == c["feature_plans"] == [] for c in calendars)
    assert call("year?year=2028", who=reader)["milestones"] == []
    for invalid in ("year", "year?year=bad", "year?year=1899", "year?year=2026-04"):
        call(invalid, expected=400)

    assert read_workbook(base64.b64decode(call("template")["file"])) == {PLAN: []}
    template = call("template?sample=1")
    downloaded = read_workbook(base64.b64decode(template["file"]))
    assert list(downloaded) == [PLAN]
    assert all(len(row["转测时间"]) == 10 for _, row in downloaded[PLAN])
    assert list(downloaded[PLAN][0][1]) == ["版本号", "转测时间"]
    assert [row["版本号"].startswith(" ") for _, row in downloaded[PLAN]] == [False, True, False, True, True, False]
    assert not call("preview", template)["invalid"]
    tickets = call("template?kind=tickets&sample=1")
    assert read_workbook(base64.b64decode(call("template?kind=tickets")["file"])) == {TICKETS: []}
    assert list(read_workbook(base64.b64decode(tickets["file"]))) == [TICKETS]
    call("template?kind=tickets", expected=403, who=reader)
    call("sfds", {}, 403, reader, "POST")
    call("sfds", {}, 409, admin, "POST")
    assert "reason" in call("sfds", who=reader)["refresh"]
    call("preview", dict(tickets, kind="plan"), 400)
    call("preview", dict(template, kind="tickets"), 400)
    assert call("preview", tickets)["invalid"] == 3
    orphan = book({PLAN: [["  F1", "2026-12-01"]]})
    assert call("preview", orphan)["errors"][0][:3] == [PLAN, 2, "版本号"]
    call("template", expected=403, who=reader)
    sample = book(example())
    preview = call("preview", sample)
    assert not preview["invalid"] and preview["created"] > 48, preview
    assert not call("calendar")["nodes"]
    call("preview", {"feed": {"sr": []}}, 403, reader)
    call("apply", dict(sample, token=preview["token"]))
    call("apply", dict(sample, token=preview["token"]), 409)
    assert apply(sample)["unchanged"] == preview["created"]
    cal = call("calendar", who=reader)
    assert len(cal["nodes"]) == 48
    assert [t["code"] for t in cal["trunks"]] == list("ABCD")
    assert call("calendar?year=2026")["trunks"] == cal["trunks"]
    assert call("calendar?from=2026-10-01&to=2026-11-30&trunk=B")["trunks"] == cal["trunks"]
    b = next(n for n in cal["nodes"] if n["trunk"] == "B" and n["code"] == "N11")
    assert (b["actual"], b["planned"]) == (1, 2)
    assert b["stamp"] == "2026-11-18 09:00"
    origin = next(n for n in cal["nodes"] if n["trunk"] == "B" and n["code"] == "N10")
    branches = call("branches?id="+str(origin["id"]), who=reader)
    assert len(branches["branches"]) == origin["branches"] == 1
    assert branches["branches"][0]["branch"] == "feature/log-sync"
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
    assert FEATURES in read_workbook(base64.b64decode(call("template?kind=details")["file"]))
    assert len(details["targets"]) == 2
    assert {w["number"] for w in details["links"]} == {"DI-108", "SR-1024"}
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
    # Replan an old node with a separate code; do not replace actuals or links.
    plan = book({PLAN: [["B", "V11", "2026-12-31 23:59"], ["B", "V13", "2027-01-01"],
                        ["新分支", "V13", "2027-01-01 11:00"], ["新分支", "V14", "2027-01-01 12:00"]]}, legacy=True)
    report = apply(plan)
    assert report["updated"] == 1 and report["created"] == 3, report
    assert apply(plan)["unchanged"] == 4
    window = "calendar?from=2026-12-31&to=2027-01-01"
    cross = call(window, who=reader)
    assert len(cross["nodes"]) == 4 and cross["previous"] == "2026-12-18" and not cross["next"]
    changed, new_node = call(window+"&trunk=B")["nodes"]
    assert changed["id"] == b["id"] and changed["packed"] == b["packed"] and changed["actual"] == 2
    assert new_node["test_plan"] == "2027-01-01 00:00" and not new_node["packed"] and not new_node["tested"]
    assert call(trace)["links"][0]["delivery"] == "已交付"
    assert next(t for t in call(trace)["targets"] if t["id"] == route["id"])["stamp"] == changed["stamp"]
    assert next(m for m in call("search?q=SR-1024")["matches"] if m["node"] == b["id"])["stamp"] == changed["stamp"]
    empty = call("calendar?from=2026-12-19&to=2026-12-30")
    assert empty["nodes"] == [] and empty["next"] == "2026-12-31"
    for value in ("from=2026-01-01", "to=2026-01-02", "from=x&to=y",
                  "from=2026-01-02&to=2026-01-01", "from=2026-01-01&to=2026-12-31"):
        call("calendar?"+value, expected=400)
    bad_plan = book({PLAN: [["B", "N11", "2027-01-02"], ["A", "new", ""],
                            ["A", "other", "2027-02-31"], ["B", "V11", "2027-01-01"], ["B", "V11", "2027-01-02"]]}, legacy=True)
    failed = call("preview", bad_plan)
    assert not failed["token"] and failed["invalid"] == 4, failed
    assert call(window)["serial"] == cross["serial"]
    apply(book({NODES: [["A", "C1", "V11", "", "", "2026-11-01"]]}))
    assert call("preview", book({PLAN: [["A", "V11", "2026-12-01"]]}, legacy=True))["invalid"] == 1

    # A missing serial table must not cause a 500, reset links or allow stale writes.
    old_serial = call("calendar")["serial"]
    stale = call("preview", template)["token"]
    with app.connect() as db:
        db.execute("DROP TABLE rel_version")
    recovered = call("calendar")["serial"]
    assert recovered != old_serial
    call("apply", dict(template, token=stale), 409)
    call("strategy", dict(serial=old_serial, name="旧页面"), 409)
    assert call(trace)["links"][0]["delivery"] == "已交付"
    app.init_db()
    assert call("calendar")["serial"] == recovered
    assert not call("preview", book({PLAN: [["V11", "2027-01-01", "", ""]]}))["token"]
    # V11 and D01 each occur more than once, but only B / N11 carries D01.
    inferred = book({PLAN: [["V11", "2026-12-31 23:59", "D01", "2026-12-28 11:00"]]})
    assert apply(inferred)["updated"] == 1
    assert apply(inferred)["unchanged"] == 1
    inferred_route = next(r for r in call(path+"actual")["items"] if r["rev"] == "D01")
    assert inferred_route["code"] == "F-207" and inferred_route["feature_test_plan"] == "2026-12-28 11:00"
    ambiguous = book({PLAN: [["V11", "2027-01-01", "D02", "2026-12-29"],
                             ["V13", "2027-01-01", "D01", "2026-12-29"]]})
    assert call("preview", ambiguous)["invalid"] == 2
    collision = book({PLAN: [["B / V11", "2027-01-01", "D02", "2026-12-29"],
                             ["B / N11", "2027-01-01", "", ""]]})
    assert call("preview", collision)["invalid"] == 1
    # A qualified legacy target keeps its original code, actuals and SR state.
    existing = book({PLAN: [["B / V11", "2027-01-02", "D02", "2026-12-29 11:00"]]})
    assert apply(existing)["updated"] == 1
    kept = call(trace)
    assert kept["links"][0]["delivery"] == "已交付"
    changed = next(t for t in kept["targets"] if t["id"] == route["id"])
    assert changed["test_plan"] == "2027-01-02 00:00" and changed["code"] == "N11"
    assert changed["feature_test_plan"] == "2026-12-29 11:00"
    assert changed["merged"] == route["merged"] and changed["confirmed"] and changed["plan"] == route["plan"]
    assert next(t for t in kept["targets"] if t["trunk"] == "A")["feature_test_plan"] is None
    assert apply(existing)["unchanged"] == 1

    # Four visible fields, including several features per target and a standalone package.
    rows = [["M01","2028-01-05 09:00","F01","2027-12-26 11:30"],
            ["M01","2028-01-05 09:00","F02","2028-01-02 12:00"],
            ["M02","2028-02-05 09:00","F01","2028-02-01 14:00"],
            ["M03","2028-03-01 10:00","",""]]
    paired = book({PLAN: rows})
    check = call("preview", paired)
    assert check["created"] == 4 and check["token"], check
    assert not call("search?q=M01")["matches"]
    result = apply(paired)
    assert result["created"] == 4 and result["changes"] == check["changes"]
    assert apply(paired)["unchanged"] == 4
    cal = call("calendar?year=2028")
    assert len(cal["nodes"]) == 3 and len(cal["feature_plans"]) == 2
    m1, m2, m3 = cal["nodes"]
    assert all(f["origin"] == m1["id"] and f["origin_stamp"] == m1["stamp"] for f in cal["feature_plans"])
    assert (m1["branches"], m1["planned"], m1["actual"]) == (2,2,0)
    assert m2["branches"] == 1 and m3["branches"] == m3["planned"] == 0
    assert not m1["packed"] and not m1["tested"]
    features = call("branches?id="+str(m1["id"]))["branches"]
    assert {f["revision"] for f in features} == {"F01", "F02"}
    assert call("branches?id="+str(m2["id"]))["branches"][0]["feature_test_plan"] == "2028-02-01 14:00"
    one = call("calendar?from=2027-12-26&to=2027-12-26", who=reader)
    assert not one["nodes"] and len(one["feature_plans"]) == 1 and one["next"] == "2028-01-02"
    assert one["feature_plans"][0]["target"] == m1["id"]
    assert not call("calendar?from=2027-12-26&to=2027-12-26&trunk=A")["feature_plans"]
    items = call(f"package?id={m1['id']}")["items"]
    assert {item["rev"] for item in items} == {"F01", "F02"}
    assert all(not any(r[k] for k in ("merged", "plan", "confirmed")) for r in items)
    assert len(call("search?q=F01")["matches"]) == 2
    rows[0][3] = "2027-12-27 16:20"
    assert apply(book({PLAN: rows}))["updated"] == 1
    paired_trace = call("trace?id="+str(features[0]["route"]))
    assert [t["feature_test_plan"] for t in paired_trace["targets"]] == ["2027-12-27 16:20", "2028-02-01 14:00"]
    assert len(paired_trace["revisions"]) == 1
    invalid = book({PLAN:[rows[0], rows[0], ["M01","2028-01-04","F03","2028-01-02"],
                          ["M10","2028-01-02","F10",""], ["M11","2028-01-03","","2028-01-02"],
                          ["M12","2028-01-03","F10","not-a-date"], ["M13","","",""]]})
    failed = call("preview",invalid)
    assert failed["invalid"] == 6 and not failed["token"], failed
    assert not call("search?q=M10")["matches"]
    # Qualified names introduced earlier in the workbook resolve identically
    # before and after the rows have real database IDs.
    mixed = book({PLAN: [
        ["B / VX", "2029-01-03", "F-101 / D03", "2029-01-01"],
        ["VX", "2029-01-03", "FX-02", "2029-01-02"],
        ["VY", "2029-01-04", "D03", "2029-01-02"],
    ]})
    preview = call("preview", mixed)
    assert preview["created"] == 3 and "B / VX" in preview["changes"][1][2]
    assert apply(mixed)["changes"] == preview["changes"]
    assert apply(mixed)["unchanged"] == 3
    assert {m["code"] for m in call("search?q=D03")["matches"]} == {"F-101"}
    assert len(call("calendar?year=2029")["nodes"]) == 2
    # Direct entry shares the plan importer. Invalid children roll back the entire draft.
    def entry(version, time, feature=False):
        return dict(version=version, time=time, feature=feature)
    serial = call("calendar")["serial"]
    draft = dict(serial=serial, rows=[entry("WEB", "2030-03-10T15:30"), entry("WEB-F", "2030-03-05T12:00", True)])
    call("preset", draft, 403, reader)
    call("preset", dict(draft, rows=[]), 400)
    call("preset", dict(draft, rows=[draft["rows"][1]]), 400)
    call("preset", dict(draft, rows=draft["rows"] + [entry("Other", "bad", True)]), 400)
    assert not call("search?q=WEB")["matches"]
    assert call("preset", draft)["created"] == 2
    call("preset", draft, 409)
    assert call("preset", dict(draft, serial=serial+1))["unchanged"] == 2
    manual = call("calendar?year=2030")
    assert len(manual["nodes"]) == len(manual["feature_plans"]) == 1
    assert manual["feature_plans"][0]["target"] == manual["nodes"][0]["id"]
    assert apply(book({PLAN: [["WEB", "2030-03-10 15:30"], ["  WEB-F", "2030-03-06"]]}))["updated"] == 1
    annual = call("year?year=2030", who=reader)
    assert annual["nodes"][0]["test_plan"] == "2030-03-10 15:30"
    assert annual["feature_plans"][0]["stamp"] == "2030-03-06 00:00"
    assert annual["feature_plans"][0]["route"] == manual["feature_plans"][0]["route"]
    # Existing pairs, unknown or ambiguous versions, and different delivery targets.
    assert not call("preview", book({TICKETS: [["F01", "SR-X", "DI-X"]]}))["token"]
    pair = book({TICKETS: [["F01", "SR-X", "DI-X", "M01"], ["F01", "SR-X", "DI-Y", "M01"],
                           ["F01", "SR-X", "", "M02"], ["F02", "", "DI-Y"]]})
    assert apply(pair)["created"] == 4
    assert apply(pair)["unchanged"] == 4
    grouped = call("trace?id="+str(features[0]["route"]))
    assert len(grouped["pairs"]) == 2 and len(grouped["links"]) == 3
    assert len({p["sr_link"] for p in grouped["pairs"]}) == 1
    assert not call("trace?id="+str(grouped["targets"][1]["id"]))["pairs"]
    assert call(f"package?id={m1['id']}")["counts"] == {"sr": 1, "issues": 2}
    preserved = book({TICKETS: [["D02", "SR-1024", "DI-108", "B / V11"]]})
    assert apply(preserved)["created"] == 1
    assert call(trace)["links"][0]["delivery"] == "已交付"
    assert len(call(trace)["pairs"]) == 1
    assert not call("trace?id="+str(other["id"]))["pairs"]
    assert call("preview", book({TICKETS: [["WEB-F", "", ""]]}))["invalid"] == 1
    assert apply(dict(template, kind="plan"))["created"] == 6
    assert apply(dict(tickets, kind="tickets"))["created"] == 3
    assert apply(tickets)["unchanged"] == 3
    plain = simple_file({PLAN: [["P1", "2030-10-01"], ["  P1-A", "2030-09-29"],
                                ["　P1-B", "2030-09-27"], ["\tP1-C", "2030-09-26"]]}, 2)
    assert apply(plain)["created"] == 4
    assert len(call("calendar?from=2030-09-25&to=2030-09-30")["feature_plans"]) == 3
    short = simple_file({TICKETS: [["P1-A", "SR-020", "DI-020"]]}, 3)
    assert apply(short)["created"] == 1
    assert apply(short)["unchanged"] == 1
    named = book({TICKETS: [["P1-B", "来源A / SR-003", "DI-003"],
                           ["P1-B", "SR-003", "DI-004", "", "第二行补标题"]]})
    assert apply(named)["created"] == 2
    assert apply(named)["unchanged"] == 2
    assert len(call("search?q=SR-003")["matches"]) == 1
    detail = call("trace?id="+str(call("search?q=SR-003")["matches"][0]["route"]))
    assert detail["links"][0]["source"] == "来源A" and detail["links"][0]["title"] == "第二行补标题"
    assert len(detail["pairs"]) == 2
    # Picker IDs disambiguate even two versions with the same name in one trunk.
    apply(book({NODES: [["C", "picker-1", "R1", "2031-01-01"],
                       ["C", "picker-2", "R1", "2032-01-01"]]}))
    picker = call("versions")
    chosen = next(n for n in picker["versions"] if n["code"] == "picker-2")
    selected = dict(entry("C / R1", "2032-02-01T11:00"), node_id=chosen["id"])
    call("preset", dict(serial=picker["serial"], rows=[dict(selected, version="A / R1")]), 400)
    multi = dict(serial=picker["serial"], rows=[selected, entry("C-PICKER", "2032-01-30T12:00", True),
                                                entry("B / PICKER", "2032-03-01T11:00")])
    call("preset", multi, 403, reader)
    assert call("preset", multi)["target"] == chosen["id"]
    changed = call("calendar?year=2032")
    assert changed["feature_plans"][0]["target"] == chosen["id"]
    assert [n["trunk"] for n in changed["nodes"]] == ["C", "B"]
    assert call("calendar?year=2031")["nodes"][0]["test_plan"] is None
    # A feature based on B can be planned for C. Neither its source nor the
    # original package schedules change when the destination is selected.
    source = changed["nodes"][1]
    fork = dict(serial=changed["serial"], origin=source["id"], target=chosen["id"],
                version="B-F1", time="2032-03-02T09:00")
    call("fork", fork, 403, reader)
    call("fork", dict(fork, time="bad"), 400)
    call("fork", dict(fork, version="C-PICKER"), 409)
    created = call("fork", fork)
    call("fork", fork, 409)
    for code in ("B", "C"):
        view = call("calendar?from=2032-03-02&to=2032-03-02&trunk="+code)
        branch, = view["feature_plans"]
        assert branch["origin"] == source["id"] and branch["origin_trunk"] == "B"
        assert branch["origin_version"] == source["version"] and branch["origin_stamp"] == source["stamp"]
        assert branch["trunk"] == "C" and branch["target"] == chosen["id"] and branch["route"] == created["route"]
    assert not call("calendar?from=2032-03-02&to=2032-03-02&trunk=A")["feature_plans"]
    assert not call("package?id="+str(source["id"]))["groups"]
    draft = call("preset", dict(serial=created["serial"], rows=[entry("B / xx1", "2032-03-03T09:00")]))
    convert = dict(serial=draft["serial"], convert=draft["target"], origin=source["id"], target=chosen["id"])
    call("fork", convert, 403, reader)
    call("fork", dict(convert, origin=chosen["id"]), 400)
    call("fork", dict(convert, target=draft["target"]), 400)
    call("fork", dict(convert, origin=draft["target"], convert=source["id"]), 409)
    assert any(n["id"] == draft["target"] for n in call("versions")["versions"])
    result = call("fork", convert)
    assert result["version"] == "xx1" and result["stamp"] == "2032-03-03 09:00"
    assert not any(n["id"] == draft["target"] for n in call("versions")["versions"])
    assert call("trace?id="+str(result["route"]))["feature"]["origin"] == source["id"]
    standalone = call("fork", dict(serial=result["serial"], origin=source["id"], version="F-free",
                                   forked_at="2032-03-06T08:00", branch="feature/red", subsystem="Logs"))
    assert standalone["route"] is None
    match, = call("search?q=feature/red")["matches"]
    assert match["feature"] == standalone["feature"]
    pending = call(f"trace?feature={match['feature']}")
    assert not pending["targets"] and pending["feature"]["forked_at"] == "2032-03-06 08:00"
    target = dict(serial=standalone["serial"], id=standalone["feature"], target=chosen["id"],
                  revision="F-free", plan="2032-03-10T12:00", merged="2032-03-09T11:00")
    call("target", dict(target, merged="2032-03-05T12:00"), 400)
    merged = call("target", target)
    call("target", dict(target, serial=merged["serial"]), 409)
    call("route", dict(serial=merged["serial"], id=merged["route"], merged="2032-03-01",confirmed=False), 400)
    origin_change = dict(serial=merged["serial"], id=standalone["feature"], origin=source["id"])
    call("origin", dict(origin_change, forked_at="2032-03-10"), 400)
    revised = call("origin", dict(origin_change, forked_at="2032-03-07"))
    assert apply(book({FEATURES: [["", "F-free", "", "", "", "", "F-free", "2032-03-08"]]}))["updated"] == 1
    updated = call(f"trace?feature={revised['feature']}")
    assert updated["feature"]["forked_at"] == "2032-03-08 00:00"
    assert updated["targets"][0]["merged"] == "2032-03-09 11:00"
    # Corrections keep stable IDs and per-target verification, unlike a new import.
    dest = updated["targets"][0]
    node_patch = dict(id=dest["target"], serial=updated["serial"], version="V3.2-fix",
                      test_plan="2032-03-12T10:00", status="联调")
    call("node", node_patch, 403, reader)
    saved = call("node", node_patch)
    call("node", node_patch, 409)
    assert saved["stamp"] == "2032-03-12 10:00"
    call("node", dict(serial=saved["serial"], id=other["target"], packed=""), 400)
    call("route", dict(serial=saved["serial"], id=other["id"], confirmed=True, merged=""), 400)
    edit_feature = dict(id=standalone["feature"], serial=saved["serial"], name="补传修正",
                        subsystem="日志", branch="fix/retry")
    call("origin", dict(edit_feature, branch=" "), 400)
    changed = call("origin", edit_feature)
    call("route", dict(serial=changed["serial"], id=merged["route"], feature_test_plan="2032-03-08T10:00",
                       plan="", merged="", planned=False, confirmed=False))
    fixed = call(f"trace?id={merged['route']}")
    assert fixed["feature"]["branch"] == "fix/retry" and fixed["feature"]["forked_at"] == "2032-03-08 00:00"
    corrected = fixed["targets"][0]
    assert corrected["version"] == "V3.2-fix" and corrected["code"] == dest["code"]
    assert corrected["feature_test_plan"] == "2032-03-08 10:00" and not corrected["planned"]
    assert corrected["merged"] is corrected["plan"] is None
    common = call(trace)
    sr_link = next(t for t in common["links"] if t["number"] == "SR-1024")
    ticket_patch = dict(id=sr_link["ticket"], serial=common["serial"], number="SR-1024-R",
                        title="修正描述", progress="复核中")
    call("ticket", ticket_patch, 403, reader)
    call("ticket", ticket_patch)
    linked = [t for t in common["related"] if t["ticket"] == sr_link["ticket"]]
    assert len(linked) >= 2
    for target in linked:
        link = next(t for t in call(f"trace?id={target['id']}")["links"] if t["ticket"] == sr_link["ticket"])
        assert link["title"] == "修正描述" and link["number"] == "SR-1024-R" and link["progress"] == "复核中"
        assert (link["delivery"], link["verification"]) == (target["delivery"], target["verification"])
    # The annual view includes both transfer dates, never a packaging-only fallback.
    apply(book({NODES: [["B", "C41", "V41", "2040-01-03"],
                        ["B", "C42", "V42", "", "", "2040-12-31 23:59", "2041-01-01 00:00"]]}))
    transfer, = call("year?year=2040")["nodes"]
    assert transfer["version"] == "V42" and call("year?year=2041")["nodes"] == [transfer]
    serial = call("year?year=2040")["serial"]
    mark = dict(day="2040-02-29", label="特性数据结束", version="V42", time="18:00", note="含联调", serial=serial)
    for bad in (dict(day="2039-02-29"), dict(day="20400229"), dict(time="24:00"), dict(time="09:60"),
                dict(label="  "), dict(version=[]), dict(label="x"*33), dict(note="x"*301)):
        call("milestone", dict(mark, **bad), 400, method="POST")
    for method in ("POST", "PATCH", "DELETE"):
        call("milestone", mark, 403, reader, method)
    saved = call("milestone", mark, method="POST")
    call("milestone", mark, 409, method="POST")
    call("milestone", dict(mark, serial=saved["serial"]), 409, method="POST")
    transfer_mark = call("milestone", dict(day=mark["day"], label="转测", serial=saved["serial"]), method="POST")
    items = call("year?year=2040", who=reader)["milestones"]
    assert len(items) == 2 and items[0]["time"] == "" and items[1]["note"] == mark["note"]
    call("milestone", dict(mark, **saved), 409)
    changed = call("milestone", dict(mark, id=saved["id"], day="2041-02-01", serial=transfer_mark["serial"]))
    assert call("year?year=2041")["milestones"][0]["id"] == saved["id"]
    removed = call("milestone", dict(id=transfer_mark["id"], serial=changed["serial"]), method="DELETE")
    call("milestone", removed, 404, method="DELETE")
    assert call("year?year=2040")["milestones"] == []
    assert call("year?year=2040")["nodes"] == [transfer]
    app.init_db()
    assert len(call("year?year=2041")["milestones"]) == 1
    with app.connect() as db:
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    admin.addheaders = [("X-Team-Org-Path", "ess/mo")]
    assert call("year?year=2041")["milestones"] == []
    for method in ("PATCH", "DELETE"):
        call("milestone", dict(mark, id=saved["id"], serial=0), 404, method=method)
    assert not call("versions")["versions"]
    call("node", dict(node_patch, serial=0), 404)
    call("ticket", dict(ticket_patch, serial=0), 404)
    call(f"trace?feature={result['feature']}", expected=404)
    call("fork", dict(fork, serial=0), 404)
    call("preset", dict(serial=0, rows=[selected]), 400)
    assert not call("calendar")["nodes"]
    isolated = call(window)
    assert not isolated["trunks"] and not isolated["nodes"] and not isolated["previous"] and not isolated["next"]
    isolated_year = call("calendar?year=2028")
    assert isolated_year["trunks"] == isolated_year["nodes"] == isolated_year["feature_plans"] == []
    assert call("preview", tickets)["invalid"] == 3
    assert not call("search?q=SR-X")["matches"]
    call("trace?id="+str(features[0]["route"]), expected=404)
    call("branches?id="+str(b["id"]), expected=404)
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
    # Child teams choose direct-parent trunks independently. Versions and updates
    # are always local records, including when three levels use the same code.
    def team(path):
        admin.addheaders = [("X-Team-Org-Path", path)]
        return call("trunks")

    def configure(op, **body):
        return call(op, dict(serial=call("trunks")["serial"], **body), method="POST")

    def follow(*codes):
        return configure("inherit", parent=call("trunks")["parent"]["id"], codes=codes)

    def scheduled():
        return {n["code"]: n for n in call("calendar?year=2044")["nodes"]}

    assert team("ess")["parent"] is None
    call("trunks", expected=403, who=reader)
    call("trunk", {"code": "W"}, 403, reader, "POST")
    call("inherit", {"codes": ["W"]}, 403, reader, "POST")
    call("trunk", dict(code=" / ", serial=call("trunks")["serial"]), 400, method="POST")
    configure("trunk", code="W", name="组网主干")
    configure("preset", rows=[entry("W / V1", "2044-01-08"), entry("W-F", "2044-01-07", True),
                              entry("W / V2", "2044-02-08"), entry("W / V3", "2044-03-08")])
    configure("milestone", day="2044-01-09", label="上级自定义")
    source = scheduled()["V1"]
    call("node", dict(id=source["id"], serial=call("trunks")["serial"], tested="2044-01-09",
                      pack_plan="2044-01-03", packed="2044-01-04"))
    info = team("ess/es")
    assert info["trunks"] == [] and info["parent"]["name"] == "ESS"
    assert {"code": "W", "name": "组网主干"} in info["available"]
    call("inherit", dict(parent=9999, codes=["W"], serial=0), 409, method="POST")
    call("inherit", dict(parent=info["parent"]["id"], codes=["W","wrong"], serial=0), 400, method="POST")
    assert not scheduled()
    follow("W")
    old = scheduled()["V1"]
    assert old["id"] != source["id"] and old["pack_plan"] == "2044-01-03 00:00"
    assert old["tested"] is old["packed"] is None and not old["planned"]
    child_year = call("year?year=2044")
    assert len(child_year["nodes"]) == 3 and not child_year["feature_plans"] and not child_year["milestones"]
    assert not call("search?q=W-F")["matches"]
    assert not call("search?q=SR-1024")["matches"]
    call("node", dict(serial=child_year["serial"], id=source["id"], test_plan="2044-04-01"), 404)
    # Three independent local overrides: manual edit, import and preset.
    call("node", dict(serial=child_year["serial"], id=old["id"], test_plan="2044-01-15"))
    apply(book({PLAN: [["W / V2","2044-02-15"]]}))
    configure("preset", rows=[entry("W / V3", "2044-03-15")])
    stale = call("year?year=2044")["serial"]
    team("ess/sn")
    assert not scheduled()
    configure("trunk", code="SN", name="SN 独立主干")
    apply(book({PLAN: [["V1", "2044-09-30"]]}))
    assert scheduled()["V1"]["trunk"] == "SN"
    follow("W")
    team("ess/mo")
    follow("W")
    team("ess/mo/ws")
    follow("W")
    team("ess")
    call("node", dict(id=source["id"], serial=call("trunks")["serial"], pack_plan="2044-01-09",
                      test_plan="2044-01-12"))
    apply(book({PLAN: [["W / V2","2044-02-12"],["W / V3","2044-03-12"],["W / V4","2044-04-12"]]}))
    for path in ("ess/mo", "ess/mo/ws", "ess/sn"):
        team(path)
        versions = call("calendar?year=2044")["nodes"]
        v1 = next(n for n in versions if n["trunk"] == "W" and n["code"] == "V1")
        assert v1["test_plan"] == "2044-01-12 00:00"
        assert scheduled()["V4"]["test_plan"] == "2044-04-12 00:00"
    assert any(n["trunk"]=="SN" and n["test_plan"]=="2044-09-30 00:00" for n in call("year?year=2044")["nodes"])
    team("ess/es")
    call("node", dict(serial=stale, id=old["id"], test_plan="2044-01-21"), 409)
    kept = scheduled()
    assert kept["V1"]["pack_plan"] == "2044-01-09 00:00" and kept["V1"]["id"] == old["id"]
    for number in (1,2,3):
        assert kept[f"V{number}"]["test_plan"] == f"2044-0{number}-15 00:00"
    follow()
    team("ess")
    configure("preset", rows=[entry("W / V4", "2044-04-30")])
    team("ess/es")
    assert scheduled()["V4"]["test_plan"] == "2044-04-12 00:00"
    follow("W")
    assert scheduled()["V4"]["test_plan"] == "2044-04-30 00:00"
    assert scheduled()["V1"]["test_plan"] == "2044-01-15 00:00"
    app.init_db()
    assert scheduled()["V1"]["test_plan"] == "2044-01-15 00:00"
    # Parent withdraws the last planned date after recording an actual transfer.
    team("ess")
    parent_version = scheduled()["V4"]["id"]
    call("node", dict(id=parent_version, serial=call("trunks")["serial"], test_plan="", tested="2044-05-01"))
    team("ess/mo/ws")
    assert "V4" not in scheduled()
    assert not any(n["version"]=="V4" for n in call("year?year=2044")["nodes"])
    assert next(v for v in call("versions")["versions"] if v["version"]=="V4" and v["trunk"]=="W")["test_plan"] is None
    team("ess")
    configure("preset", rows=[entry("W / V4", "2044-05-03")])
    team("ess/mo/ws")
    assert scheduled()["V4"]["test_plan"] == "2044-05-03 00:00"
    # A moved team should neither follow its old parent nor opt in to a new one.
    team("ess")
    with app.connect() as db:
        units = {unit["path"]: unit["id"] for unit in app.organization_rows(db)}
    request_json(admin, base+"/api/org-units/"+str(units["ess/mo/ws"]), "PATCH", {"parent_id": units["ess/es"]})
    moved = team("ess/es/ws")
    assert moved["parent"]["name"] == "ES" and not any(t["inherit_from"] for t in moved["trunks"])
    team("ess")
    configure("preset", rows=[entry("W / V4", "2044-05-05")])
    team("ess/es/ws")
    assert scheduled()["V4"]["test_plan"] == "2044-05-03 00:00"
    with app.connect() as db:
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    # A return can precede assignment to a concrete package or test date.
    source = scheduled()["V1"]
    target = scheduled()["V4"]
    code = "RS-test-branch"
    ids = dict(origin=source["id"], version=code, forked_at="2044-04-16 12:00",
               trunk="W", plan="2044-05-02 10:00")
    call("fork", dict(ids, serial=call("trunks")["serial"], trunk="unknown"), 400)
    created = configure("fork", **ids)
    assert created["intent"] and not created.get("target")
    def flows():
        return [f for f in call("calendar?from=2044-04-18&to=2044-04-21&flow=1")["flows"]
                if f["feature"] == created["feature"]]
    a, = flows()
    assert a["trunk"] == "W" and not a["feature_test_plan"] and not a["route"] and not a["merged"]
    patch = dict(id=a["intent"], serial=created["serial"])
    call("intent",dict(patch,merged="2044-04-10"),400)
    manual = call("intent",dict(patch,merged="2044-04-30 08:00"))
    call("intent",dict(patch,merged="2044-05-02"),409)
    a, = flows()
    assert a["merged"] == "2044-04-30 08:00" and a["plan"] == ids["plan"]
    report = dict(feature=code,revision=code,trunk="W",node=target["code"],merged="2044-05-01 09:30")
    for _ in range(2):
        apply(dict(feed=dict(merges=[report])))
        a, = flows()
        assert a["route"] and not a["intent"] and a["merged"] == report["merged"] and a["plan"] == ids["plan"]
        assert a["target"] == target["id"] and not a["confirmed"]
    assert call(f"trace?id={a['route']}")["intents"] == []
    second = configure("fork", **dict(ids, version=code+"2"))
    bound = call("intent", dict(id=second["intent"], serial=second["serial"], target=target["id"]))
    assert bound["route"] and bound["target"] == target["id"]
    assert call(f"trace?id={bound['route']}")["targets"][0]["plan"] == ids["plan"]
    # A legacy clock on the fork must not reject a date-only same-day merge.
    same = configure("fork", **dict(ids, version=code+"3", plan="2044-04-16", target=target["id"]))
    call("route", dict(id=same["route"], serial=same["serial"], merged="2044-04-16", planned=True, confirmed=False))
    only_package = call("calendar?from=2044-05-03&to=2044-05-03&flow=1")
    assert not any(f["feature"]==same["feature"] for f in only_package["flows"])
    print("release smoke: PASS")


def main():
    with tempfile.TemporaryDirectory(prefix="releases-") as directory:
        os.environ.update(TEAM_LOOP_DATA_DIR=directory, TEAM_LOOP_DB_PATH=str(Path(directory)/"releases.db"),
                          TEAM_LOOP_BACKUP_DIR=str(Path(directory)/"backups"), TEAM_LOOP_ENV="gray")
        sys.path.insert(0, str(ROOT))
        import server as app
        # Legacy route schema. An upgrade should append the new time exactly once.
        with app.connect() as db:
            db.execute("""CREATE TABLE rel_route (
                id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id),
                revision INTEGER NOT NULL REFERENCES rel_revision(id),
                target INTEGER NOT NULL REFERENCES rel_node(id), plan TEXT, merged TEXT,
                planned INTEGER NOT NULL DEFAULT 1, confirmed INTEGER NOT NULL DEFAULT 0,
                UNIQUE(org,revision,target))""")
        app.init_db()
        app.init_db()
        with app.connect() as db:
            assert [r[1] for r in db.execute("PRAGMA table_info(rel_route)")].count("feature_test_plan") == 1
        server, thread = start_server(app.Handler)
        try:
            exercise(f"http://127.0.0.1:{server.server_port}", app)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)


if __name__ == "__main__":
    main()
