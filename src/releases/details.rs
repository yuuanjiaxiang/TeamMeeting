use super::*;

pub(super) fn package(ctx: &Ctx) -> Result<Value> {
    let (c, db, org) = (ctx.call, ctx.db, ctx.org.id);
    let filter = match c.q("scope") {
        "" | "plan" => "r.planned=1",
        "actual" => "r.confirmed=1",
        "missing" => "r.planned=1 AND r.confirmed=0",
        _ => return err(404, "未找到该范围"),
    };
    let page = match c.q("page") {
        "" => 1,
        s => s
            .parse::<i64>()
            .map_err(|_| Error::bad("页码无效"))?
            .clamp(1, 1000000),
    };
    let node = c.q("id").parse::<i64>().unwrap_or_default();
    if count(
        db,
        "SELECT count(*) FROM rel_node WHERE id=? AND org=?",
        [node, org],
    )? == 0
    {
        return err(404, "未找到该版本");
    }
    let groups=rows(db,&format!("SELECT f.subsystem,sum(r.planned) AS plan,sum(r.confirmed) AS actual,
        sum(r.planned=1 AND r.confirmed=0) AS missing {ROUTE} WHERE r.org=? AND r.target=? GROUP BY f.subsystem ORDER BY f.subsystem"),[org,node])?;
    let sub = c.q("sub");
    let scope =
        format!(" WHERE r.org=?1 AND r.target=?2 AND (?3='' OR f.subsystem=?3) AND {filter}");
    let counts=one(db,&format!("SELECT count(DISTINCT CASE WHEN t.kind='sr' THEN t.id END) AS sr,
        count(DISTINCT CASE WHEN t.kind='issue' THEN t.id END) AS issues {ROUTE}
        JOIN rel_link l ON l.route=r.id AND l.org=r.org JOIN rel_ticket t ON t.id=l.ticket AND t.org=l.org {scope}"),
        params![org,node,sub])?;
    let items=rows(db,&format!("SELECT r.*,f.name,f.code,f.subsystem,v.code AS rev,o.trunk AS source,o.version AS origin_version,
        count(CASE WHEN t.kind='sr' THEN 1 END) AS sr,count(CASE WHEN t.kind='issue' THEN 1 END) AS issues {ROUTE}{ORIGIN}
        LEFT JOIN rel_link l ON l.route=r.id AND l.org=r.org LEFT JOIN rel_ticket t ON t.id=l.ticket AND t.org=l.org {scope}
        GROUP BY r.id ORDER BY r.confirmed,r.merged IS NULL,f.code,v.code LIMIT 12 OFFSET ?4"),params![org,node,sub,(page-1)*12])?;
    Ok(json!({"groups":groups,"counts":counts,"items":items,"page":page,"size":12}))
}

pub(super) fn trace(ctx: &Ctx) -> Result<Value> {
    let (c, db, org) = (ctx.call, ctx.db, ctx.org.id);
    let route = one(
        db,
        &format!("SELECT r.id,v.feature {ROUTE} WHERE r.id=? AND r.org=?"),
        params![c.q("id"), org],
    )?
    .unwrap_or_default();
    let feature = integer(&route["feature"])
        .or_else(|| c.q("feature").parse().ok())
        .unwrap_or_default();
    let f=one(db,&format!("SELECT f.*,n.trunk,n.code AS source,n.version,{STAMP} AS stamp FROM rel_feature f JOIN rel_node n
        ON n.id=f.origin AND n.org=f.org WHERE f.id=? AND f.org=?"),[feature,org])?.ok_or_else(||Error(404,"未找到特性或交付记录".into()))?;
    let revisions = rows(
        db,
        "SELECT code FROM rel_revision WHERE org=? AND feature=? ORDER BY id",
        [org, feature],
    )?
    .into_iter()
    .map(|v| v["code"].clone())
    .collect::<Vec<_>>();
    let targets=rows(db,&format!("SELECT r.*,v.code AS rev,n.trunk,n.code,n.version,n.packed,n.pack_plan,n.tested,n.test_plan,{STAMP} AS stamp {ROUTE}
        WHERE r.org=? AND f.id=? ORDER BY stamp,n.trunk,v.code"),[org,feature])?;
    let mut result =
        json!({"feature":f,"revisions":revisions,"targets":targets,"links":[],"related":[]});
    if let Some(rid) = integer(&route["id"]) {
        let args = [org, rid];
        result["links"]=json!(rows(db,"SELECT l.*,t.source,t.number,t.kind,t.title,t.progress,a.code AS verified_node,b.code AS delivered_node
            FROM rel_link l JOIN rel_ticket t ON t.id=l.ticket AND t.org=l.org LEFT JOIN rel_node a ON a.id=l.verified_at AND a.org=l.org
            LEFT JOIN rel_node b ON b.id=l.delivered_at AND b.org=l.org WHERE l.org=? AND l.route=? ORDER BY t.kind DESC,t.number",args)?);
        result["related"]=json!(rows(db,"SELECT l.ticket,r.id,n.trunk,n.version,v.code AS rev,f.code,l.verification,l.delivery
            FROM rel_link current JOIN rel_link l ON l.ticket=current.ticket AND l.org=current.org
            JOIN rel_route r ON r.id=l.route AND r.org=l.org JOIN rel_node n ON n.id=r.target AND n.org=r.org
            JOIN rel_revision v ON v.id=r.revision AND v.org=r.org JOIN rel_feature f ON f.id=v.feature AND f.org=v.org
            WHERE current.org=? AND current.route=? ORDER BY n.trunk,n.version",args)?);
        result["pairs"]=json!(rows(db,"SELECT p.sr_link,p.issue_link FROM rel_pair p JOIN rel_link s ON s.org=p.org AND s.id=p.sr_link
            JOIN rel_link i ON i.org=p.org AND i.id=p.issue_link AND i.route=s.route WHERE p.org=? AND s.route=?",args)?);
    }
    Ok(result)
}
pub(super) fn search(ctx: &Ctx) -> Result<Value> {
    let (db, org, q) = (ctx.db, ctx.org.id, ctx.call.q("q").trim());
    if q.is_empty() || q.chars().count() > 100 {
        return Ok(json!({"matches":[]}));
    }
    let args = params![org, q];
    let mut result=rows(db,&format!("SELECT n.id AS node,n.trunk,n.version,n.code,{STAMP} AS stamp FROM rel_node n
        WHERE n.org=?1 AND instr(lower(n.trunk||' '||n.version||' '||n.code),lower(?2)) ORDER BY stamp DESC LIMIT 12"),args)?;
    result.extend(rows(db,&format!("SELECT f.id AS feature,n.id AS node,n.trunk,n.version,{STAMP} AS stamp,f.code,f.name,v.code AS rev
        FROM rel_feature f JOIN rel_node n ON n.id=f.origin AND n.org=f.org JOIN rel_revision v ON v.org=f.org AND v.feature=f.id
        WHERE f.org=?1 AND instr(lower(f.code||' '||f.name||' '||f.branch||' '||v.code),lower(?2))
        AND NOT EXISTS (SELECT 1 FROM rel_route r WHERE r.org=f.org AND r.revision=v.id)
        ORDER BY f.code=?2 DESC,stamp DESC LIMIT 12"),args)?);
    result.extend(rows(db,&format!("SELECT r.id AS route,r.target AS node,n.trunk,n.version,{STAMP} AS stamp,f.code,f.name,
        v.code AS rev,r.feature_test_plan,t.number,t.source {ROUTE} LEFT JOIN rel_link l ON l.org=r.org AND l.route=r.id
        LEFT JOIN rel_ticket t ON t.id=l.ticket AND t.org=l.org AND instr(lower(t.number),lower(?2))
        WHERE r.org=?1 AND (t.id IS NOT NULL OR instr(lower(f.code||' '||f.name||' '||f.branch||' '||v.code),lower(?2)))
        GROUP BY r.id,t.id ORDER BY t.number=?2 DESC,f.code=?2 DESC,stamp DESC LIMIT 24"),args)?);
    Ok(json!({"matches":result}))
}
