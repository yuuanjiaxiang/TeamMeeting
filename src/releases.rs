//! Release views and milestones share the team's revision with imports and inherited schedules.
mod details;
mod edit;
mod trunks;
use crate::{api::Ctx, db::*, err, Error, Result};
use rusqlite::{params, Connection};
use serde_json::{json, Value};
pub use trunks::detach;

const STAMP: &str = "coalesce(n.test_plan,n.tested,n.packed,n.pack_plan)";
const ROUTE:&str=" FROM rel_route r JOIN rel_revision v ON v.id=r.revision AND v.org=r.org
 JOIN rel_feature f ON f.id=v.feature AND f.org=r.org JOIN rel_node n ON n.id=r.target AND n.org=r.org";
const ORIGIN: &str = " JOIN rel_node o ON o.id=f.origin AND o.org=f.org";

// A pre-release database may have been restored while the server was running.
// Re-check under an immediate transaction before performing a repair.
pub fn ready(db: &Connection) -> Result<bool> {
    Ok(count(db,"SELECT count(*) FROM sqlite_schema WHERE type='table' AND name IN
        ('rel_version','rel_trunk','rel_node','rel_route','rel_revision','rel_feature','rel_ticket',
         'rel_link','rel_pair','rel_strategy','rel_milestone','rel_sfds','rel_sfds_sync')",[])?==13 &&
        count(db,"SELECT (SELECT count(*) FROM pragma_table_info('rel_node') WHERE name IN ('follow_test_plan','follow_pack_plan','follow_version'))
             + (SELECT count(*) FROM pragma_table_info('rel_trunk') WHERE name IN ('inherit_from','follow_name'))
             + (SELECT count(*) FROM pragma_table_info('rel_feature') WHERE name='forked_at')
             + (SELECT count(*) FROM pragma_table_info('rel_revision') WHERE name IN ('sfds_no','sfds_manual'))
             + (SELECT count(*) FROM pragma_table_info('rel_ticket') WHERE name='sfds_auto')
             + (SELECT count(*) FROM pragma_table_info('rel_link') WHERE name='sfds_auto')
             + (SELECT count(*) FROM pragma_table_info('rel_route') WHERE name IN ('feature_test_plan','sfds_scope'))",[])?==12)
}
pub fn repair(db: &Connection) -> Result<()> {
    if ready(db)? {
        return Ok(());
    }
    let missing_serial = count(
        db,
        "SELECT count(*) FROM sqlite_schema WHERE type='table' AND name='rel_version'",
        [],
    )? == 0;
    // Only generated DDL, never any seed rows. Add old columns before their indexes.
    let (tables, indexes) = include_str!("releases/schema.sql")
        .split_once("-- indexes")
        .ok_or_else(Error::internal)?;
    db.execute_batch(tables)?;
    for (table, column, definition) in [
        ("rel_node", "follow_version", "INTEGER NOT NULL DEFAULT 0"),
        ("rel_node", "follow_pack_plan", "INTEGER NOT NULL DEFAULT 0"),
        ("rel_node", "follow_test_plan", "INTEGER NOT NULL DEFAULT 0"),
        (
            "rel_trunk",
            "inherit_from",
            "INTEGER REFERENCES org_units(id)",
        ),
        ("rel_trunk", "follow_name", "INTEGER NOT NULL DEFAULT 0"),
        ("rel_feature", "forked_at", "TEXT"),
        ("rel_route", "feature_test_plan", "TEXT"),
        ("rel_route", "sfds_scope", "TEXT"),
        ("rel_revision", "sfds_no", "TEXT"),
        ("rel_revision", "sfds_manual", "INTEGER NOT NULL DEFAULT 0"),
        ("rel_ticket", "sfds_auto", "INTEGER NOT NULL DEFAULT 0"),
        ("rel_link", "sfds_auto", "INTEGER NOT NULL DEFAULT 0"),
    ] {
        if count(
            db,
            "SELECT count(*) FROM pragma_table_info(?) WHERE name=?",
            [table, column],
        )? == 0
        {
            db.execute(
                &format!("ALTER TABLE {table} ADD COLUMN {column} {definition}"),
                [],
            )?;
        }
    }
    if missing_serial {
        db.execute("INSERT INTO rel_version(org,revision) SELECT org,1+(random() & 4503599627370495)
           FROM (SELECT org FROM rel_node UNION SELECT org FROM rel_strategy UNION SELECT org FROM rel_milestone)",[])?;
    }
    db.execute_batch(indexes)?;
    Ok(())
}

fn year(ctx: &Ctx) -> Result<Value> {
    let year = ctx.call.q("year");
    if year.len() != 4 || !year.bytes().all(|b| b.is_ascii_digit()) || year < "1900" {
        return err(400, "请选择有效的年份");
    }
    let start = format!("{year}-01-01");
    let end = format!("{year}-12-31 23:59");
    let args = params![ctx.org.id, start, end];
    let nodes = rows(
        ctx.db,
        "SELECT id,trunk,version,test_plan,tested,follow_test_plan FROM rel_node WHERE org=?1
        AND (test_plan BETWEEN ?2 AND ?3 OR tested BETWEEN ?2 AND ?3)",
        args,
    )?;
    let features=rows(ctx.db,&format!("SELECT r.id AS route,r.feature_test_plan AS stamp,v.code AS version,f.branch,n.trunk,n.version AS main_version
        {ROUTE} WHERE r.org=? AND r.feature_test_plan BETWEEN ? AND ?"),args)?;
    let labels = rows(
        ctx.db,
        "SELECT id,day,time,label,version,note FROM rel_milestone
        WHERE org=? AND deleted_at IS NULL AND day BETWEEN ? AND ? ORDER BY day,time,id",
        args,
    )?;
    Ok(json!({"year":year,"nodes":nodes,"feature_plans":features,"milestones":labels}))
}
fn milestone(ctx: &Ctx) -> Result<i64> {
    let db = ctx.db;
    let b = &ctx.body;
    let org = ctx.org.id;
    let mut key = 0;
    if ctx.call.method != "POST" {
        key = b["id"]
            .as_i64()
            .filter(|id| *id > 0)
            .ok_or_else(|| Error::bad("请选择有效的记录"))?;
        if count(
            db,
            "SELECT count(*) FROM rel_milestone WHERE org=? AND id=? AND deleted_at IS NULL",
            [org, key],
        )? == 0
        {
            return err(404, "找不到该日历标记");
        }
        if ctx.call.method == "DELETE" {
            db.execute(
                "UPDATE rel_milestone SET deleted_at=? WHERE org=? AND id=?",
                params![now(), org, key],
            )?;
            return Ok(key);
        }
    }
    for (field, label, size) in [
        ("day", "日期", 10),
        ("time", "时间", 5),
        ("label", "标签", 32),
        ("version", "版本号", 160),
        ("note", "备注", 300),
    ] {
        if b.get(field)
            .is_some_and(|v| !v.is_string() || text(v).chars().count() > size)
        {
            return err(400, format!("请检查{label}，最长 {size} 字"));
        }
    }
    let (day, time, label, version, note) = (
        text(&b["day"]),
        text(&b["time"]),
        text(&b["label"]),
        text(&b["version"]),
        text(&b["note"]),
    );
    if label.is_empty() {
        return err(400, "请输入标签或选择常用节点");
    }
    if day < "1900-01-01" || date(day).is_err() {
        return err(400, "请选择有效的日期");
    }
    if !time_valid(time) {
        return err(400, "时间格式应为 HH:MM");
    }
    if count(db,"SELECT count(*) FROM rel_milestone WHERE org=? AND day=? AND time=? AND label=? AND version=? AND deleted_at IS NULL AND id<>?",
        params![org,day,time,label,version,key])?>0{
        return err(409,"该日期、时间和版本下已有同名标记，请直接编辑");
    }
    if key == 0 {
        db.execute(
            "INSERT INTO rel_milestone(org,day,time,label,version,note) VALUES(?,?,?,?,?,?)",
            params![org, day, time, label, version, note],
        )?;
        key = db.last_insert_rowid();
    } else {
        db.execute(
            "UPDATE rel_milestone SET day=?,time=?,label=?,version=?,note=? WHERE org=? AND id=?",
            params![day, time, label, version, note, org, key],
        )?;
    }
    Ok(key)
}
fn methods(db: &Connection, org: i64) -> Result<Vec<Value>> {
    let mut methods = vec![
        json!("UT"),
        json!("IT"),
        json!("台架验证"),
        json!("整机验证"),
    ];
    methods.extend(
        rows(
            db,
            "SELECT name FROM rel_strategy WHERE org=? ORDER BY id",
            [org],
        )?
        .into_iter()
        .map(|r| r["name"].clone()),
    );
    Ok(methods)
}
fn calendar(ctx: &Ctx) -> Result<Value> {
    let db = ctx.db;
    let org = ctx.org.id;
    let call = ctx.call;
    let methods = methods(db, org)?;
    let mut out = json!({"methods":methods});
    let (from, to, trunk);
    if !call.q("from").is_empty() || !call.q("to").is_empty() {
        let (a, b) = (date(call.q("from"))?, date(call.q("to"))?);
        if !(0..168).contains(&(b - a).num_days()) {
            return err(400, "请选择 1 到 168 天的时段");
        }
        from = a.to_string();
        to = format!("{b} 23:59");
        trunk = call.q("trunk");
        for (field, cmp, bound, aggregate) in
            [("previous", "<", &from, "max"), ("next", ">", &to, "min")]
        {
            let sql=format!("SELECT substr({aggregate}(stamp),1,10) AS day FROM (
                SELECT {aggregate}({STAMP}) AS stamp FROM rel_node n WHERE n.org=?1 AND (?2='' OR n.trunk=?2) AND {STAMP}{cmp}?3
                UNION ALL SELECT {aggregate}(r.feature_test_plan) {ROUTE}{ORIGIN}
                WHERE r.org=?1 AND (?2='' OR n.trunk=?2 OR o.trunk=?2) AND r.feature_test_plan{cmp}?3)");
            out[field] =
                one(db, &sql, params![org, trunk, bound])?.unwrap_or_default()["day"].clone();
        }
    } else {
        let years:Vec<Value>=rows(db,&format!("SELECT substr({STAMP},1,4) AS y FROM rel_node n WHERE n.org=?1 AND {STAMP} IS NOT NULL
           UNION SELECT substr(feature_test_plan,1,4) FROM rel_route WHERE org=?1 AND feature_test_plan IS NOT NULL ORDER BY y DESC"),[org])?
           .into_iter().map(|v|v["y"].clone()).collect();
        let chosen = match call.q("year") {
            "" => years.first().map(text).unwrap_or(""),
            y => y,
        };
        from = format!("{chosen}-01-01");
        to = format!("{chosen}-12-31 23:59");
        trunk = "";
        out["year"] = json!(chosen);
        out["years"] = json!(years);
    }
    let args = params![org, trunk, from, to];
    // A feature can be forked and merged without its own transfer schedule.
    // Scope by the visible source, retaining all targets (including other trunks).
    if call.q("graph") == "1" {
        out["forks"] = json!(rows(db, &format!("SELECT f.id AS feature,f.code,f.name,f.branch,f.origin,f.forked_at,
            r.id AS route,r.target,r.plan,r.merged,r.confirmed,r.feature_test_plan,v.code AS revision,
            t.trunk,t.version AS main_version,coalesce(t.test_plan,t.tested,t.packed,t.pack_plan) AS target_stamp
            FROM rel_node n JOIN rel_feature f ON f.org=n.org AND f.origin=n.id
            LEFT JOIN rel_revision v ON v.org=f.org AND v.feature=f.id
            LEFT JOIN rel_route r ON r.org=v.org AND r.revision=v.id
            LEFT JOIN rel_node t ON t.org=r.org AND t.id=r.target
            WHERE n.org=?1 AND (?2='' OR n.trunk=?2) AND {STAMP} BETWEEN ?3 AND ?4
            ORDER BY n.id,f.code,r.id"), args)?);
    }
    out["feature_plans"]=json!(rows(db,&format!("SELECT r.id AS route,r.target,r.feature_test_plan AS stamp,v.code AS version,
        f.id AS feature,f.branch,n.trunk,f.forked_at,r.plan,r.merged,r.confirmed,f.origin,o.trunk AS origin_trunk,
        o.version AS origin_version,o.code AS origin_code,coalesce(o.test_plan,o.tested,o.packed,o.pack_plan) AS origin_stamp,
        n.version AS main_version,n.test_plan AS main_test_plan,{STAMP} AS target_stamp {ROUTE}{ORIGIN}
        WHERE r.org=?1 AND (?2='' OR n.trunk=?2 OR o.trunk=?2) AND r.feature_test_plan BETWEEN ?3 AND ?4
        ORDER BY r.feature_test_plan,n.trunk,v.code,r.id"),args)?);
    out["nodes"]=json!(rows(db,&format!("SELECT n.*,{STAMP} AS stamp,t.name AS model,
        (SELECT count(*) FROM rel_feature f WHERE f.org=n.org AND f.origin=n.id)
        + count(DISTINCT CASE WHEN r.feature_test_plan IS NOT NULL AND origin.origin<>n.id THEN origin.id END) AS branches,
        count(CASE WHEN r.planned=1 THEN 1 END) AS planned,coalesce(sum(r.confirmed),0) AS actual,
        count(CASE WHEN r.planned=1 AND r.confirmed=0 THEN 1 END) AS missing
        FROM rel_node n JOIN rel_trunk t ON t.org=n.org AND t.code=n.trunk
        LEFT JOIN rel_route r ON r.org=n.org AND r.target=n.id
        LEFT JOIN rel_revision v ON v.org=r.org AND v.id=r.revision
        LEFT JOIN rel_feature origin ON origin.org=v.org AND origin.id=v.feature
        WHERE n.org=?1 AND (?2='' OR n.trunk=?2) AND {STAMP} BETWEEN ?3 AND ?4
        GROUP BY n.id ORDER BY stamp,n.trunk,n.code"),args)?);
    Ok(out)
}
fn branches(ctx: &Ctx) -> Result<Value> {
    let org = ctx.org.id;
    let key = ctx.call.q("id").parse::<i64>().unwrap_or(0);
    if count(
        ctx.db,
        "SELECT count(*) FROM rel_node WHERE org=? AND id=?",
        [org, key],
    )? == 0
    {
        return err(404, "未找到该版本");
    }
    let branches=rows(ctx.db,"WITH scheduled AS (
        SELECT v.feature,r.id AS route,v.code AS revision,r.feature_test_plan FROM rel_route r
        JOIN rel_revision v ON v.id=r.revision AND v.org=r.org
        WHERE r.org=?1 AND r.target=?2 AND r.feature_test_plan IS NOT NULL)
        SELECT f.id,f.code,f.name,f.branch,s.route,s.revision,s.feature_test_plan FROM rel_feature f
        LEFT JOIN scheduled s ON s.feature=f.id WHERE f.org=?1 AND (f.origin=?2 OR s.route IS NOT NULL)
        ORDER BY f.branch,f.code,s.feature_test_plan",[org,key])?;
    Ok(json!({"branches":branches}))
}
pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    ctx.org.require_path(ctx.call.header("x-team-org-path"))?;
    let db = ctx.db;
    let org = ctx.org.id;
    let serial = count(
        db,
        "SELECT coalesce((SELECT revision FROM rel_version WHERE org=?),0)",
        [org],
    )?;
    let mut result = match parts[1] {
        "milestone" => {
            if ctx.body["serial"].as_i64() != Some(serial) {
                return err(409, "版本数据已更新，请刷新后重试");
            }
            let id = milestone(ctx)?;
            db.execute("INSERT INTO rel_version(org,revision) VALUES(?,1) ON CONFLICT(org) DO UPDATE SET revision=revision+1",[org])?;
            ctx.audit().log(
                db,
                "releases.milestone",
                "release",
                org,
                "更新版本管理",
                json!({"id":id,"method":ctx.call.method}),
            )?;
            return Ok(json!({"id":id,"serial":serial+1}));
        }
        "trunks" | "trunk" | "inherit" => return trunks::route(ctx, parts[1], serial),
        "search" => details::search(ctx)?,
        "trace" => details::trace(ctx)?,
        "package" => details::package(ctx)?,
        op @ ("node" | "ticket" | "origin" | "fork" | "target" | "sr" | "route" | "strategy") => {
            return edit::route(ctx, op, serial)
        }
        "calendar" => calendar(ctx)?,
        "year" => year(ctx)?,
        "branches" => branches(ctx)?,
        "versions" => {
            json!({"versions":rows(db,&format!("SELECT n.id,n.trunk,n.code,n.version,n.test_plan FROM rel_node n
            WHERE n.org=? ORDER BY n.trunk,{STAMP} DESC,n.code"),[org])?})
        }
        _ => return err(404, "没有该版本管理接口"),
    };
    if matches!(parts[1], "calendar" | "year") {
        result["trunks"] = json!(rows(
            db,
            "SELECT code,name,inherit_from FROM rel_trunk WHERE org=? ORDER BY code",
            [org]
        )?);
        result["team"] = ctx.org.selected["name"].clone();
    }
    result["serial"] = json!(serial);
    Ok(result)
}
