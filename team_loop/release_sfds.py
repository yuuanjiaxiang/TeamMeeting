"""Reconcile a validated STAR snapshot against local feature versions, never across teams."""
from collections import defaultdict
import json
import re

from .common import AppError, now_iso
from .database import write_audit
from .release_import import Importer, feed_rows
from .release_trunks import advance
from .star_sfds import DONE, SyncError


def documents(db, org):
    return {row["number"]: json.loads(row["document"]) for row in db.execute(
        "SELECT number,document FROM rel_sfds WHERE org=? ORDER BY number DESC", (org,))}


def walk(items):
    for req in items:
        yield req
        yield from walk(req["children"])


def match_revision(row, numbers, names):
    """Never infer a delivery relationship from a translated display title alone."""
    values = [row[key].strip().casefold() for key in ("revision", "feature", "branch", "name")]
    if re.search(r"(?:^|[.-])build\d{8,}$", values[0]):
        return None
    ids, english = set(), set()
    for value in values:
        if re.search(r"(?:^|[.-])build\d{8,}$", value):
            continue
        for key in (value, *re.split(r"[./\\\s]+", value)):
            if key in numbers:
                ids.add(numbers[key])
            if key in names:
                english.update(names[key])
    matches = ids or english
    return next(iter(matches)) if len(matches) == 1 else None


def bind(db, org, op, body, report):
    """An explicit selection (including opting out) belongs to one revision only."""
    if "sfdsNo" not in body and "sfdsScope" not in body:
        return
    number = body.get("sfdsNo")
    if not isinstance(number, str):
        raise AppError(400, "请选择有效的 STAR 特性")
    revision = report["version"] if op == "fork" else body.get("revision")
    if not isinstance(revision, str):
        raise AppError(400, "请选择对应的子系统节点")
    row = db.execute("SELECT id,sfds_no FROM rel_revision WHERE org=? AND feature=? AND code=?",
                     (org, report["feature"], revision)).fetchone()
    if not row:
        raise AppError(400, "未找到本特性的子系统节点")
    doc = db.execute("SELECT document FROM rel_sfds WHERE org=? AND number=?", (org, number)).fetchone()
    if number and not doc:
        raise AppError(400, "本团队没有该 STAR 特性，请重新选择")
    if op == "target":
        if not number or row["sfds_no"] != number:
            raise AppError(409, "特性关联已变更，请重新打开")
    else:
        if row["sfds_no"] != (number or None):
            # Do not reuse a previous SFDS's partial selection for a different feature.
            db.execute("UPDATE rel_route SET sfds_scope=NULL WHERE org=? AND revision=? AND confirmed=0",
                       (org, row["id"]))
        db.execute("UPDATE rel_revision SET sfds_no=?,sfds_manual=1 WHERE org=? AND id=?",
                   (number or None, org, row["id"]))
    if "sfdsScope" in body:
        scope = body["sfdsScope"]
        if not report.get("route") or not doc or not isinstance(scope, list):
            raise AppError(400, "请先选择特性和目标包")
        available = {x["businessNo"] for x in walk(json.loads(doc[0])["requirements"]) if x["subType"] == "SR"}
        if not all(isinstance(x, str) and x in available for x in scope):
            raise AppError(400, "所选 SR 不属于该特性")
        db.execute("UPDATE rel_route SET sfds_scope=? WHERE org=? AND id=? AND revision=?",
                   (json.dumps(sorted(set(scope))), org, report["route"], row["id"]))
    report["sfdsNo"] = number


def reconcile(db, org, docs=None):
    """Also run locally on a new version/target. Never perform network I/O here."""
    docs = documents(db, org) if docs is None else docs
    if not docs:
        return
    names = defaultdict(set)
    numbers = {no.casefold(): no for no in docs}
    for no, doc in docs.items():
        if doc["nameEn"]:
            names[doc["nameEn"].casefold()].add(no)
    matches = {}
    for row in db.execute("""SELECT v.id, v.code AS revision,v.sfds_no,v.sfds_manual,f.code AS feature,f.name,f.branch
            FROM rel_revision v JOIN rel_feature f ON f.id=v.feature AND f.org=v.org WHERE v.org=?""", (org,)):
        no = row["sfds_no"] if row["sfds_manual"] else match_revision(row, numbers, names)
        if no != row["sfds_no"]:
            db.execute("UPDATE rel_revision SET sfds_no=? WHERE org=? AND id=?", (no, org, row["id"]))
        if no:
            matches[row["id"]] = no

    sources = defaultdict(set)
    for number, source in db.execute("SELECT number,source FROM rel_ticket WHERE org=? AND kind='sr'", (org,)):
        sources[number].add(source)
    # One SR can occur under several SFDS. Prefer the live record over a frozen historical one.
    latest = {}
    for doc in sorted(docs.values(), key=lambda v: (v["process"] not in DONE, v["sfdsNo"])):
        for req in walk(doc["requirements"]):
            if req["subType"] == "SR":
                latest[req["businessNo"]] = req
    desired, feed = set(), []
    for row in db.execute("""SELECT r.id,r.revision,r.sfds_scope,f.code AS feature,v.code AS rev,n.trunk,n.code AS node
            FROM rel_route r JOIN rel_revision v ON v.org=r.org AND v.id=r.revision
            JOIN rel_feature f ON f.org=v.org AND f.id=v.feature JOIN rel_node n ON n.org=r.org AND n.id=r.target
            WHERE r.org=? AND r.confirmed=0 AND v.sfds_no IS NOT NULL""", (org,)):
        no = matches[row["revision"]]
        scope = set(json.loads(row["sfds_scope"])) if row["sfds_scope"] is not None else None
        for item in walk(docs[no]["requirements"]):
            number = item["businessNo"]
            key = row["id"], number
            if item["subType"] != "SR" or key in desired or (scope is not None and number not in scope):
                continue
            desired.add(key)
            if len(sources[number]) > 1:
                continue  # Ambiguous source. Keep the tree, never merge different local tickets.
            req = latest[number]
            feed.append(dict(source=next(iter(sources[number]), "研发"), number=number, title=req["name"],
                             progress=req["process"], feature=row["feature"], revision=row["rev"],
                             trunk=row["trunk"], node=row["node"]))
    for start in range(0, len(feed), 10000):
        report = Importer(db, org, True, sfds_auto=True).run(feed_rows({"sr": feed[start:start+10000]}))
        if report["invalid"]:
            raise SyncError("SFDS 工单未通过本地关联校验")

    # Only withdraw obsolete, untouched machine links. Tickets and human work are retained.
    auto = db.execute("""SELECT l.id,l.route,t.number FROM rel_link l
        JOIN rel_ticket t ON t.org=l.org AND t.id=l.ticket
        JOIN rel_route r ON r.org=l.org AND r.id=l.route AND r.confirmed=0
        WHERE l.org=? AND l.sfds_auto=1 AND t.kind='sr' AND l.strategy IS NULL AND l.evidence IS NULL
        AND l.verification IS NULL AND l.delivery IS NULL AND l.verified_at IS NULL AND l.delivered_at IS NULL
        AND NOT EXISTS(SELECT 1 FROM rel_pair p WHERE p.org=l.org AND p.sr_link=l.id)""", (org,)).fetchall()
    db.executemany("DELETE FROM rel_link WHERE id=? AND org=? AND sfds_auto=1",
                   [(r["id"], org) for r in auto if (r["route"], r["number"]) not in desired])


def save_snapshot(db, org, catalog, stats, user_id=None):
    before = db.total_changes
    # Absence from a list page is never a deletion signal for historical SFDS.
    db.executemany("""INSERT INTO rel_sfds(org,number,document) VALUES(?,?,?)
        ON CONFLICT(org,number) DO UPDATE SET document=excluded.document
        WHERE rel_sfds.document<>excluded.document""",
        [(org, no, json.dumps(doc, ensure_ascii=False, sort_keys=True)) for no, doc in catalog.items()])
    if db.total_changes != before:
        reconcile(db, org)
        advance(db, org)
        write_audit(db, user_id, "releases.sfds", "release", org, "同步特性与需求清单", stats)
    stamp = now_iso()
    db.execute("""INSERT INTO rel_sfds_sync(org,last_success,last_attempt,error,stats) VALUES(?,?,?,NULL,?)
        ON CONFLICT(org) DO UPDATE SET last_success=excluded.last_success,last_attempt=excluded.last_attempt,
        error=NULL,stats=excluded.stats""", (org, stamp, stamp, json.dumps(stats)))


def summary(db, org):
    state = db.execute("SELECT last_success,last_attempt,error,stats FROM rel_sfds_sync WHERE org=?", (org,)).fetchone()
    return dict(state, stats=json.loads(state["stats"] or "{}")) if state else None


def catalog(db, org, query):
    docs = documents(db, org)
    for doc in docs.values():
        doc["versions"] = []
    for row in db.execute("""SELECT v.sfds_no,f.id AS feature,v.code AS revision,r.id AS route,n.trunk,n.version
            FROM rel_revision v JOIN rel_feature f ON f.id=v.feature AND f.org=v.org
            LEFT JOIN rel_route r ON r.org=v.org AND r.revision=v.id
            LEFT JOIN rel_node n ON n.org=r.org AND n.id=r.target
            WHERE v.org=? AND v.sfds_no IS NOT NULL ORDER BY v.code,n.trunk,n.version""", (org,)):
        if row["sfds_no"] in docs:
            docs[row["sfds_no"]]["versions"].append(dict(row))
    return dict(items=list(docs.values()), sync=summary(db, org))


def for_feature(db, org, feature, options):
    route, revision = options.get('id'), options.get('revision')
    rows = db.execute("""SELECT DISTINCT d.document FROM rel_revision v
        JOIN rel_sfds d ON d.org=v.org AND d.number=v.sfds_no
        WHERE v.org=? AND v.feature=? AND (? IS NULL OR v.code=?)
        AND (? IS NULL OR v.id=(SELECT revision FROM rel_route WHERE org=? AND id=?))""",
        (org, feature, revision, revision, route, org, route))
    return [json.loads(row[0]) for row in rows]
