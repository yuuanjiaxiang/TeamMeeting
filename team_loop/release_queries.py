"""Team-scoped reads for the transfer timeline, packages, search and feature drilldown."""
from datetime import date

from .common import AppError, rows_to_list
from .release_import import methods

# A rescheduled transfer stays at its planned date even when a package already exists.
DATE = "coalesce(n.test_plan,n.tested,n.packed,n.pack_plan)"
JOIN = """ FROM rel_route r JOIN rel_revision v ON v.id=r.revision AND v.org=r.org
           JOIN rel_feature f ON f.id=v.feature AND f.org=r.org JOIN rel_node n ON n.id=r.target AND n.org=r.org """
WITH_ORIGIN = JOIN + " JOIN rel_node o ON o.id=f.origin AND o.org=f.org "
SCOPE = {"plan": "r.planned=1", "actual": "r.confirmed=1", "missing": "r.planned=1 AND r.confirmed=0"}


def branch_flows(db, params, result):
    # The annual transfer calendar stays event-based. A branch can span an
    # entire timeline window even when none of its milestones falls inside it.
    sql = f"""WITH destinations AS (
        SELECT r.revision,r.id AS route,NULL AS intent,r.target,n.trunk,n.version AS main_version,
               {DATE} AS target_stamp,r.feature_test_plan,r.plan,r.merged,r.confirmed,r.planned
        FROM rel_route r JOIN rel_node n ON n.id=r.target AND n.org=r.org WHERE r.org=:org
        UNION ALL
        SELECT revision,NULL,id,NULL,trunk,NULL,NULL,feature_test_plan,plan,merged,0,1
        FROM rel_intent WHERE org=:org
    ), flows AS (
        SELECT v.id AS rev_id,v.code AS version,f.id AS feature,f.name,f.branch,f.forked_at,f.origin,
               o.trunk AS origin_trunk,o.version AS origin_version,
               coalesce(o.test_plan,o.tested,o.packed,o.pack_plan) AS origin_stamp,
               d.*,coalesce(d.merged,d.plan,d.feature_test_plan,f.forked_at,d.target_stamp,
                           o.test_plan,o.tested,o.packed,o.pack_plan) AS stamp
        FROM rel_revision v JOIN rel_feature f ON f.org=v.org AND f.id=v.feature
        JOIN rel_node o ON o.org=f.org AND o.id=f.origin
        LEFT JOIN destinations d ON d.revision=v.id
        WHERE v.org=:org AND (:filter='' OR o.trunk=:filter OR d.trunk=:filter)
    )"""
    window = """SELECT * FROM flows WHERE stamp IS NOT NULL AND
        min(stamp,ifnull(forked_at,stamp),ifnull(feature_test_plan,stamp),
            coalesce(merged,plan,target_stamp,stamp))<=:end AND
        max(stamp,ifnull(forked_at,stamp),ifnull(feature_test_plan,stamp),
            coalesce(merged,plan,target_stamp,stamp))>=:start
        ORDER BY origin_trunk, forked_at, feature, version, stamp, trunk, route"""
    args = dict(params, filter=params.get("trunk", ""))
    result["flows"] = rows_to_list(db.execute(sql + window, args))
    if not result["flows"]:
        # Offer the nearest plan even if its package has no date or does not exist yet.
        previous, following = db.execute(sql + """
            SELECT max(CASE WHEN stamp<:start THEN stamp END),
                   min(CASE WHEN stamp>:end THEN stamp END) FROM flows""", args).fetchone()
        if previous:
            result["previous"] = max(result.get("previous") or previous[:10], previous[:10])
        if following:
            result["next"] = min(result.get("next") or following[:10], following[:10])


def calendar(db, org, query):
    result = dict(methods=methods(db, org))
    params = {"org": org}
    where = "n.org=:org"
    feature_where = "r.org=:org AND r.feature_test_plan IS NOT NULL"
    if "from" in query or "to" in query:
        try:
            start, end = (date.fromisoformat(query[k]) for k in ("from", "to"))
        except (ValueError, KeyError):
            raise AppError(400, "请提供有效的起止日期") from None
        if not 0 <= (end-start).days < 168:
            raise AppError(400, "请选择 1 到 168 天的时段")
        params.update(start=start.isoformat(), end=end.isoformat()+" 23:59")
        if query.get("trunk"):
            params["trunk"] = query["trunk"]
            where += " AND n.trunk=:trunk"
            feature_where += " AND (n.trunk=:trunk OR o.trunk=:trunk)"
        # An empty period still has useful navigation, even across a long gap.
        for key, sign, bound, order in (("previous", "<", "start", "DESC"), ("next", ">", "end", "ASC")):
            row = db.execute(f"""SELECT {DATE} FROM rel_node n WHERE {where}
                AND {DATE}{sign}:{bound} ORDER BY {DATE} {order} LIMIT 1""", params).fetchone()
            feature = db.execute("SELECT r.feature_test_plan"+WITH_ORIGIN+f""" WHERE {feature_where}
                AND r.feature_test_plan{sign}:{bound} ORDER BY r.feature_test_plan {order} LIMIT 1""", params).fetchone()
            candidates = [item[0][:10] for item in (row, feature) if item]
            result[key] = (max if key == "previous" else min)(candidates, default=None)
        if query.get("flow") == "1":
            branch_flows(db, params, result)
        where += f" AND {DATE} BETWEEN :start AND :end"
        feature_where += " AND r.feature_test_plan BETWEEN :start AND :end"
    else:
        # Keep the original year API for existing integrations.
        years = [r[0] for r in db.execute(f"""SELECT DISTINCT substr({DATE},1,4) AS y
            FROM rel_node n WHERE org=? AND {DATE} IS NOT NULL UNION SELECT substr(feature_test_plan,1,4) FROM rel_route
            WHERE org=? AND feature_test_plan IS NOT NULL ORDER BY y DESC""", (org, org))]
        params["year"] = query.get("year") or (years[0] if years else "")
        result.update(years=years, year=params["year"])
        where += f" AND substr({DATE},1,4)=:year"
        feature_where += " AND substr(r.feature_test_plan,1,4)=:year"
    result["trunks"] = rows_to_list(db.execute(
        "SELECT code,name,inherit_from FROM rel_trunk WHERE org=? ORDER BY code", (org,)))
    result["feature_plans"] = rows_to_list(db.execute(f"""SELECT r.id AS route,r.target,
        r.feature_test_plan AS stamp,r.feature_test_plan,v.code AS version,f.id AS feature,f.branch,f.name,n.trunk,
        f.forked_at,r.plan,r.merged,r.confirmed,
        f.origin,o.trunk AS origin_trunk,o.version AS origin_version,o.code AS origin_code,
        coalesce(o.test_plan,o.tested,o.packed,o.pack_plan) AS origin_stamp,
        n.version AS main_version,n.test_plan AS main_test_plan,{DATE} AS target_stamp""" + WITH_ORIGIN +
        f" WHERE {feature_where} ORDER BY r.feature_test_plan,n.trunk,v.code,r.id", params))
    result["nodes"] = rows_to_list(db.execute(f"""SELECT n.*, {DATE} AS stamp, t.name AS model,
        (SELECT count(*) FROM rel_feature f WHERE f.org=n.org AND f.origin=n.id)
        + count(DISTINCT CASE WHEN r.feature_test_plan IS NOT NULL AND origin.origin<>n.id
                              THEN origin.id END) AS branches,
        count(CASE WHEN r.planned=1 THEN 1 END) AS planned, coalesce(sum(r.confirmed),0) AS actual,
        count(CASE WHEN r.planned=1 AND r.confirmed=0 THEN 1 END) AS missing
        FROM rel_node n JOIN rel_trunk t ON t.org=n.org AND t.code=n.trunk
        LEFT JOIN rel_route r ON r.org=n.org AND r.target=n.id
        LEFT JOIN rel_revision v ON v.org=r.org AND v.id=r.revision
        LEFT JOIN rel_feature origin ON origin.org=v.org AND origin.id=v.feature
        WHERE {where} GROUP BY n.id ORDER BY stamp,n.trunk,n.code""", params))
    return result


def versions(db, org, query):
    """Only load package identities for the picker, never its feature tree."""
    nodes = db.execute(f"""SELECT n.id,n.trunk,n.code,n.version,n.test_plan
        FROM rel_node n WHERE n.org=? ORDER BY n.trunk,{DATE} DESC,n.code""", (org,))
    return {"versions": rows_to_list(nodes)}


def branches(db, org, query):
    origin = query.get("id")
    if not db.execute("SELECT id FROM rel_node WHERE org=? AND id=?", (org, origin)).fetchone():
        raise AppError(404, "未找到该版本")
    return dict(branches=rows_to_list(db.execute("""WITH scheduled AS (
        SELECT v.feature,r.id AS route,v.code AS revision,r.feature_test_plan
        FROM rel_route r JOIN rel_revision v ON v.id=r.revision AND v.org=r.org
        WHERE r.org=:org AND r.target=:id AND r.feature_test_plan IS NOT NULL)
        SELECT f.id,f.code,f.name,f.branch,s.route,s.revision,s.feature_test_plan
        FROM rel_feature f LEFT JOIN scheduled s ON s.feature=f.id
        WHERE f.org=:org AND (f.origin=:id OR s.route IS NOT NULL)
        ORDER BY f.branch,f.code,s.feature_test_plan""", {"org": org, "id": origin})))


def package(db, org, query):
    scope = SCOPE.get(query.get("scope", "plan"))
    node, sub = query.get("id"), query.get("sub")
    try:
        page = min(1000000, max(1, int(query.get("page", "1"))))
    except ValueError:
        raise AppError(400, "页码无效") from None
    if not scope or not db.execute("SELECT id FROM rel_node WHERE id=? AND org=?", (node, org)).fetchone():
        raise AppError(404, "未找到该版本或范围")
    base = " WHERE r.org=? AND r.target=?"
    args = [org, node]
    groups = rows_to_list(db.execute("""SELECT f.subsystem, sum(r.planned) AS plan,
        sum(r.confirmed) AS actual, sum(r.planned=1 AND r.confirmed=0) AS missing"""
        + JOIN + base + " GROUP BY f.subsystem ORDER BY f.subsystem", args))
    if sub:
        base += " AND f.subsystem=?"
        args.append(sub)
    where = base + " AND " + scope
    counts = dict(db.execute("""SELECT count(DISTINCT CASE WHEN t.kind='sr' THEN t.id END) AS sr,
        count(DISTINCT CASE WHEN t.kind='issue' THEN t.id END) AS issues""" + JOIN +
        " JOIN rel_link l ON l.route=r.id JOIN rel_ticket t ON t.id=l.ticket" + where, args).fetchone())
    size = 12
    items = rows_to_list(db.execute("""SELECT r.*, f.name, f.code, f.subsystem, v.code AS rev,
        o.trunk AS source, o.version AS origin_version,
        count(CASE WHEN t.kind='sr' THEN 1 END) AS sr, count(CASE WHEN t.kind='issue' THEN 1 END) AS issues"""
        + JOIN + """ JOIN rel_node o ON o.id=f.origin LEFT JOIN rel_link l ON l.route=r.id
        LEFT JOIN rel_ticket t ON t.id=l.ticket""" + where +
        " GROUP BY r.id ORDER BY r.confirmed,r.merged IS NULL,f.code,v.code LIMIT ? OFFSET ?",
        (*args, size, (page-1)*size)))
    return dict(groups=groups, counts=counts, items=items, page=page, size=size)


def trace(db, org, query):
    route = db.execute("SELECT r.id,v.feature"+JOIN+" WHERE r.id=? AND r.org=?", (query.get("id"), org)).fetchone()
    feature = route["feature"] if route else query.get("feature")
    f = db.execute(f"""SELECT f.*,n.trunk,n.code AS source,n.version,{DATE} AS stamp
        FROM rel_feature f JOIN rel_node n ON n.id=f.origin WHERE f.id=? AND f.org=?""",
        (feature, org)).fetchone()
    if not f:
        raise AppError(404, "未找到特性或交付记录")
    revisions = [row[0] for row in db.execute("SELECT code FROM rel_revision WHERE org=? AND feature=? ORDER BY id",
                                              (org, f["id"]))]
    targets = rows_to_list(db.execute(f"""SELECT r.*,v.code AS rev,n.trunk,n.code,n.version,n.packed,
        n.pack_plan,n.tested,n.test_plan,{DATE} AS stamp""" + JOIN +
        " WHERE r.org=? AND f.id=? ORDER BY stamp,n.trunk,v.code", (org, f["id"])))
    intents = rows_to_list(db.execute("""SELECT i.*,v.code AS rev FROM rel_intent i
        JOIN rel_revision v ON v.id=i.revision AND v.org=i.org
        WHERE i.org=? AND v.feature=? ORDER BY i.trunk,i.id""", (org, f["id"])))
    if not route:
        return dict(feature=dict(f), revisions=revisions, targets=targets, intents=intents, links=[], related=[])
    links = rows_to_list(db.execute("""SELECT l.*, t.source,t.number,t.kind,t.title,t.progress,
        a.code AS verified_node, b.code AS delivered_node FROM rel_link l JOIN rel_ticket t ON t.id=l.ticket
        LEFT JOIN rel_node a ON a.id=l.verified_at LEFT JOIN rel_node b ON b.id=l.delivered_at
        WHERE l.org=? AND l.route=? ORDER BY t.kind DESC,t.number""", (org, route["id"])))
    related = rows_to_list(db.execute("""SELECT l.ticket,r.id,n.trunk,n.version,v.code AS rev,
        f.code,l.verification,l.delivery FROM rel_link current
        JOIN rel_link l ON l.ticket=current.ticket AND l.org=current.org
        JOIN rel_route r ON r.id=l.route JOIN rel_node n ON n.id=r.target
        JOIN rel_revision v ON v.id=r.revision JOIN rel_feature f ON f.id=v.feature
        WHERE current.org=? AND current.route=? ORDER BY n.trunk,n.version""", (org, route["id"])))
    pairs = rows_to_list(db.execute("""SELECT p.sr_link, p.issue_link FROM rel_pair p
        JOIN rel_link s ON s.org=p.org AND s.id=p.sr_link
        JOIN rel_link i ON i.org=p.org AND i.id=p.issue_link AND i.route=s.route
        WHERE p.org=? AND s.route=?""", (org, route["id"])))
    return dict(feature=dict(f), revisions=revisions, targets=targets, intents=intents, links=links, related=related, pairs=pairs)


def search(db, org, query):
    term = query.get("q", "").strip()
    if not term or len(term) > 100:
        return {"matches": []}
    result = rows_to_list(db.execute(f"""SELECT n.id AS node,n.trunk,n.version,n.code,{DATE} AS stamp
        FROM rel_node n WHERE n.org=? AND instr(lower(n.trunk||' '||n.version||' '||n.code),lower(?))
        ORDER BY stamp DESC LIMIT 12""", (org, term)))
    result.extend(rows_to_list(db.execute(f"""SELECT f.id AS feature, n.id AS node, n.trunk,n.version,
        {DATE} AS stamp, f.code, f.name, v.code AS rev, i.id AS intent,i.trunk AS dest,i.merged,i.plan
        FROM rel_feature f JOIN rel_node n ON n.id=f.origin AND n.org=f.org
        JOIN rel_revision v ON v.org=f.org AND v.feature=f.id
        LEFT JOIN rel_intent i ON i.org=v.org AND i.revision=v.id
        WHERE f.org=? AND instr(lower(f.code||' '||f.name||' '||f.branch||' '||v.code||' '||coalesce(v.sfds_no,'')),lower(?))
        AND (i.id IS NOT NULL OR NOT EXISTS (SELECT 1 FROM rel_route r WHERE r.org=f.org AND r.revision=v.id))
        ORDER BY f.code=? DESC,stamp DESC LIMIT 12""", (org, term, term))))
    result.extend(rows_to_list(db.execute(f"""SELECT r.id AS route,r.target AS node, n.trunk,n.version,
        {DATE} AS stamp, f.code, f.name, v.code AS rev,r.feature_test_plan,t.number,t.source""" + JOIN +
        """ LEFT JOIN rel_link l ON l.org=r.org AND l.route=r.id
        LEFT JOIN rel_ticket t ON t.id=l.ticket AND instr(lower(t.number),lower(?))
        WHERE r.org=? AND (t.id IS NOT NULL OR instr(lower(f.code||' '||f.name||' '||f.branch||' '||v.code||' '||coalesce(v.sfds_no,'')),lower(?)))
        GROUP BY r.id,t.id ORDER BY t.number=? DESC,f.code=? DESC,stamp DESC LIMIT 24""",
        (term, org, term, term, term))))
    return {"matches": result}
