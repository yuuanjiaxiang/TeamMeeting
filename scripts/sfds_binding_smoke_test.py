"""HTTP contract: a local SFDS is bound to a revision, never to every package."""
import os
from pathlib import Path
import sys
import tempfile

from forum_smoke_test import ROOT, login, request_json, start_server
from sfds_smoke_test import feature, sr, ar


def seed(app, team="ess/mo/rs"):
    from team_loop.release_import import Importer, preset_rows
    from team_loop import release_sfds, star_sfds
    with app.connect() as db:
        org = next(u["id"] for u in app.organization_rows(db) if u["path"] == team)
        result = Importer(db, org, True).run(preset_rows([
            dict(version="V"+str(i), feature=False, time=f"2026-12-{i+10} 10:00") for i in range(1,4)]))
        assert not result["invalid"], result
        docs = {}
        for item in star_sfds.sfds_nodes([feature("S100", "FeaExample"), feature("S200","FeaSecondary")],"RS"):
            item.update(requirementsReady=True, requirements=star_sfds.requirements(
                [sr("SR1",[ar("AR1")]),sr("SR2")] if item["sfdsNo"]=="S100" else [sr("SR3")]))
            docs[item["sfdsNo"]] = item
        release_sfds.save_snapshot(db,org,docs,{},None)
        ids = {r["version"]:r["id"] for r in db.execute("SELECT id,version FROM rel_node WHERE org=?", (org,))}
    return ids


def exercise(app, url):
    ids = seed(app)
    viewer = login(url, "admin", "admin123")
    viewer.addheaders = [("X-Team-Org-Path","ess/mo/rs")]
    def get(op):
        return request_json(viewer, url+"/api/releases/"+op)

    def save(op, status=200, **fields):
        return request_json(viewer, url+"/api/releases/"+op, "PATCH" if op=="origin" else "POST",
                            dict(serial=get("sfds")["serial"], **fields), expected=status)

    def scope(route):
        payload = get("trace?id="+str(route))
        return {r["number"] for r in payload["links"]}

    assert len(get("sfds")["items"]) == 2
    args = dict(origin=ids["V1"],target=ids["V2"],version="custom",sfdsNo="S100")
    save("fork",400,**args,sfdsScope=["SR3"])
    save("fork",400,origin=ids["V1"],version="custom",sfdsNo="UNKNOWN")
    first = save("fork",**args,sfdsScope=["SR1"])
    assert scope(first["route"]) == {"SR1"}
    second = save("target", id=first["feature"],revision="custom",target=ids["V3"],sfdsNo="S100",sfdsScope=["SR2"])
    assert scope(second["route"]) == {"SR2"}
    save("origin",id=first["feature"],branch="FeaSecondary",name="renamed")
    assert scope(first["route"]) == {"SR1"} and scope(second["route"]) == {"SR2"}
    save("origin",id=first["feature"],revision="custom",sfdsNo="")
    assert not scope(first["route"]) and not scope(second["route"])
    auto = save("fork",origin=ids["V1"],version="V1.FeaExample.01")
    assert get("trace?feature="+str(auto["feature"]))["sfds"][0]["sfdsNo"]=="S100"
    save("origin",id=auto["feature"],revision="V1.FeaExample.01",sfdsNo="S200")
    assert get("trace?feature="+str(auto["feature"]))["sfds"][0]["sfdsNo"]=="S200"
    viewer.addheaders = [("X-Team-Org-Path","ess/mo/ws")]
    assert not get("sfds")["items"]
    print("PASS STAR binding, manual override, opt-out, distinct per-package scopes, invalid selection rollback and isolation")


def main():
    with tempfile.TemporaryDirectory(prefix="star-binding-") as folder:
        os.environ.pop("TEAM_LOOP_SFDS_CONFIG", None)
        os.environ.update(TEAM_LOOP_DB_PATH=str(Path(folder)/"test.db"),TEAM_LOOP_ENV="gray",
                          TEAM_LOOP_DATA_DIR=folder,TEAM_LOOP_BACKUP_DIR=str(Path(folder)/"backups"))
        sys.path.insert(0,str(ROOT))
        import server as app
        app.init_db()
        server, thread = start_server(app.Handler)
        try:
            exercise(app,"http://127.0.0.1:"+str(server.server_port))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)


if __name__ == "__main__":
    main()
