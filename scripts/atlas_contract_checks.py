"""HTTP contracts for the four-map workspace, using temporary organizations and accounts."""
import http.cookiejar
from urllib.request import HTTPCookieProcessor, build_opener

from organization_scope_smoke_test import expect_http_status, request_json


def exercise(app, org, base):
    with app.connect() as conn:
        conn.execute("UPDATE users SET role='admin' WHERE username='peer'")
        people={r["username"]:dict(r) for r in conn.execute("""SELECT u.id,u.username,m.id AS member
            FROM users u JOIN members m ON m.user_id=u.id""")}
    def login(name):
        o=build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        request_json(o,base,"/api/login","POST",{"username":name,"password":"admin123" if name=="admin" else "maps-test-password"})
        return o
    root,lead,staff,admin=(login(n) for n in ("admin","reviewer","pl","peer"))
    def call(actor, path="", method="GET", body=None, unit="MO", status=200):
        ep="/api/team-maps"+path
        if status!=200:
            return expect_http_status(actor,base,ep,status,method,body,org[unit]["path"])
        return request_json(actor,base,ep,method,body,org[unit]["path"])
    def grant(name,unit,key,mode,tree=False):
        return call(root,"/grants","POST",dict(user_id=people[name]["id"],org_id=org[unit]["id"],map_key=key,mode=mode,subtree=tree))
    def add(actor, kind, unit="WS", **kw):
        return call(actor,"/entries","POST",dict(kind=kind,org_id=org[unit]["id"],day="2026-11-01",**kw),unit)["id"]
    ws,mo=org["WS"]["id"],org["MO"]["id"]
    mid=people["pl"]["member"]
    call(build_opener(),status=401)
    for o in [lead,staff,admin]:
        call(o,"/grants",status=403)
    assert "team-maps" not in request_json(admin,base,"/api/me")["permissions"]["modules"]
    call(root,"/compare",status=404)
    grant("reviewer","MO","all","edit",True)
    only=grant("pl","WS","talent","self")
    grant("peer","WS","organization","read")
    call(lead,"/grants",status=403)
    call(staff,"/talent",unit="RS",status=403)
    call(lead,"/business",unit="ESS",status=403)
    assert set(call(lead,"/business?scope=self")["maps"]["business"]["edit"])=={mo}
    assert call(lead,"/organization?scope=tree")["maps"]["organization"]["edit"] == [mo]
    assert call(lead,"/organization",unit="WS")["maps"]["organization"]["edit"] == [ws]
    assert {p["org_id"] for p in call(root,"/talent")["people"]} == {mo}
    assert call(root)["root"] and not call(lead)["root"]
    call(root,"/entries?scope=tree","POST",dict(kind="activity",org_id=ws,day="2026-11-01",title="其他层"),status=403)
    assert len(call(staff,"/talent",unit="WS")["people"])==1
    call(admin,"/talent",unit="WS",status=403)
    def role(title,unit,parent=None):
        return add(lead,"role",unit,title=title,parent_role_id=parent,member_id=mid if unit=="WS" else None,
                   requirements=[3,3,4,4,2,2],readiness="培养中",plan="现场带教")
    parent=role("交付负责人","MO")
    child=role("模块主管","WS",parent)
    leaf=role("现场责任人","WS",child)
    roles=call(lead,"/organization")["entries"]
    assert [r["id"] for r in roles]==[parent]
    call(lead,f"/entries/{parent}","PATCH",{**roles[0],"member_id":mid},status=400)
    sub=call(lead,"/organization",unit="WS")
    assert {r["id"] for r in sub["entries"]}=={child,leaf}
    assert sub["references"]==[dict(id=parent,kind="role",team="MO",title="交付负责人")]
    assert not call(admin,"/organization",unit="WS")["references"]
    row=next(r for r in sub["entries"] if r["id"]==child)
    assert row["member_id"]==mid and row["parent_role_id"]==parent
    call(lead,f"/entries/{child}","PATCH",row,status=403)
    call(root,f"/entries/{child}/history",status=403)
    call(lead,f"/entries/{child}","PATCH",{**row,"parent_role_id":leaf},unit="WS",status=400)
    sibling=role("兄弟团队岗位","RS")
    call(lead,f"/entries/{child}","PATCH",{**row,"parent_role_id":sibling},unit="WS",status=403)
    call(lead,f"/entries/{child}","PATCH",{**row,"title":"模块交付"},unit="WS")
    call(lead,f"/entries/{child}","PATCH",row,unit="WS",status=409)
    assert len(call(lead,f"/entries/{child}/history",unit="WS")["versions"])==2
    call(admin,f"/entries/{child}","PATCH",row,unit="WS",status=403)
    gid=call(lead,"/entries","POST",{
        "kind":"goal","org_id":mo,"day":"2026-11-01","title":"缩短交付","baseline":10,"current":8,"target":5,
        "unit":"工作日","due":"2026-12-31"})["id"]
    add(lead,"project",goal_id=gid,role_id=child,title="交付检查",member_id=mid,due="2026-12-15",state="进行中")
    assert len(call(lead,"/business?scope=self")["entries"])==1
    assert len(call(root,"/business?scope=tree")["entries"])==1
    sub_goal=dict(kind="goal",org_id=ws,day="2026-11-01",title="现场交付",goal_id=gid,
                  baseline=1,current=3,target=4,unit="次",due="2026-12-31")
    sub_id=call(lead,"/entries","POST",sub_goal,unit="WS")["id"]
    add(lead,"project",goal_id=sub_id,role_id=parent,title="交付核对",member_id=mid,due="2026-12-15",state="进行中")
    business=call(lead,"/business",unit="WS")
    assert {r["org_id"] for r in business["entries"]+business["related"]}=={ws}
    assert {r["id"] for r in business["references"]}=={gid,parent}
    assert next(r for r in business["entries"] if r["id"]==sub_id)["goal_id"]==gid
    call(lead,"/entries","POST",{**sub_goal,"goal_id":sub_id},unit="WS",status=403)
    call(root,"/entries","POST",{**sub_goal,"org_id":mo,"goal_id":sub_id},status=403)
    local_grant=grant("peer","WS","business","edit")
    assert not call(admin,"/business",unit="WS")["references"]
    call(admin,"/entries","POST",sub_goal,unit="WS",status=403)
    call(root,f"/grants/{local_grant['id']}","DELETE",{"version":local_grant["version"]})
    call(admin,"/business",unit="WS",status=403)
    qualitative = dict(kind="goal",org_id=mo,day="2026-11-01",due="2026-12-31",title="交接演练",
                       mode="定性目标",stage="进行中",criteria="独立完成交接",update_note="完成首次演练")
    call(lead,"/entries","POST",{**qualitative,"criteria":" "},status=400)
    call(lead,"/entries","POST",{**qualitative,"stage":"未知"},status=400)
    qid = call(lead,"/entries","POST",qualitative)["id"]
    row = next(x for x in call(lead,"/business?scope=self")["entries"] if x["id"]==qid)
    assert row["criteria"] == qualitative["criteria"] and "target" not in row
    add(lead,"assessment",member_id=mid,role_id=child,levels=[3,3,2,3,2,1],evidence="交付演示及复盘")
    private=add(lead,"follow",member_id=mid,title="一对一",note="仅记录人的备忘",visibility="仅记录人")
    shared=add(lead,"follow",member_id=mid,title="成长沟通",note="下次独立主持",visibility="授权范围内")
    add(staff,"milestone",member_id=mid,title="独立交付",note="完成验收")
    for actor,unit in ((root,"WS"),(staff,"WS")):
        rows=call(actor,f"/talent?member={mid}",unit=unit)["entries"]
        assert private not in {r["id"] for r in rows} and shared in {r["id"] for r in rows}
        call(actor,f"/entries/{private}/history",unit=unit,status=404)
    call(root,f"/talent?member={mid}",status=403)
    own_note=next(r for r in call(lead,f"/talent?member={mid}",unit="WS")["entries"] if r["id"]==private)
    call(lead,f"/entries/{private}","PATCH",{**own_note,"visibility":"授权范围内","note":"同意分享的摘要"},unit="WS")
    assert [v["note"] for v in call(staff,f"/entries/{private}/history",unit="WS")["versions"]]==["同意分享的摘要"]
    self_rows=call(staff,"/talent",unit="WS")
    call(staff,f"/entries/{shared}","PATCH",next(r for r in self_rows["entries"] if r["id"]==shared),unit="WS",status=403)
    call(staff,f"/talent?member={people['reviewer']['member']}",unit="WS",status=403)
    add(lead,"activity",title="团队日",note="协作环节")
    with app.connect() as conn:
        conn.execute("""INSERT INTO thank_you_votes(voter_id,receiver_id,week_start,evidence,created_at)
            VALUES(?,?, '2026-11-02','协作','2026-11-04T10:00:00')""",(people["reviewer"]["id"],people["pl"]["id"]))
        conn.execute("""INSERT INTO team_moments(org_unit_id,title,story,event_date,created_by,created_at,updated_at)
            VALUES(?,'交付时刻','复盘','2026-11-07',?,'2026-11-07','2026-11-07')""",(ws,people["pl"]["id"]))
    climate=call(root,"/climate?month=2026-11",unit="WS")
    totals=climate["months"]["2026-11"]
    assert totals==dict(activity=1,thanks=1,moments=1),totals
    assert [r["source"] for r in climate["events"]]==["moments","activity"]
    upper=call(root,"/climate?month=2026-11&scope=tree")
    assert upper["months"]["2026-11"]==dict(activity=0,thanks=1,moments=0)
    assert upper["events"]==[] and upper["entries"]==[]
    assert not call(lead,"/climate?month=2026-11")["sources"]["thanks"]
    with app.connect() as conn:
        conn.execute("UPDATE users SET classification_pending=1 WHERE id=?",(people["pl"]["id"],))
    call(staff,"/talent",unit="WS",status=403)
    with app.connect() as conn:
        conn.execute("UPDATE users SET classification_pending=0 WHERE id=?",(people["pl"]["id"],))
    call(root,f"/grants/{only['id']}","DELETE",{"version":99},status=409)
    call(root,f"/grants/{only['id']}","DELETE",{"version":only["version"]})
    call(staff,"/talent",unit="WS",status=403)
    expect_http_status(admin,base,f"/api/users/{people['admin']['id']}",403,"PATCH",{"display_name":"protected"})
    expect_http_status(admin,base,f"/api/users/{people['reviewer']['id']}",403,"PATCH",{"display_name":"protected"})
    request_json(root,base,f"/api/users/{people['admin']['id']}","PATCH",{"username":"renamed-root"})
    assert call(root)["root"]
    print("PASS atlas: whitelist, root identity, team isolation, ancestor links, cycles, revisions, talent privacy, aggregate thanks and live revocation")
