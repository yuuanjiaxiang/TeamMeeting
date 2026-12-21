//! Only planned fields follow a direct parent. The original import and the
//! native endpoints share the same three SQL statements and per-team revisions.
use super::*;
use rusqlite::named_params;
use std::collections::{BTreeSet, HashSet, VecDeque};

pub(super) fn advance(db: &Connection, org: i64) -> Result<()> {
    db.execute("INSERT INTO rel_version(org,revision) VALUES(?,1) ON CONFLICT(org) DO UPDATE SET revision=revision+1",[org])?;
    Ok(())
}
pub fn detach(db: &Connection, org: i64) -> Result<()> {
    let changed=db.execute("UPDATE rel_trunk SET inherit_from=NULL,follow_name=0 WHERE org=? AND (inherit_from IS NOT NULL OR follow_name=1)",[org])?;
    let cleared=db.execute("UPDATE rel_node SET follow_version=0,follow_test_plan=0,follow_pack_plan=0 WHERE org=? AND (follow_version OR follow_test_plan OR follow_pack_plan)",[org])?;
    if changed + cleared > 0 {
        advance(db, org)?
    }
    Ok(())
}

fn sync(db: &Connection, parent: i64, child: i64) -> Result<usize> {
    let mut total = 0;
    for sql in include_str!("../../team_loop/sync_plans.sql")
        .split(';')
        .filter(|s| !s.trim().is_empty())
    {
        total += db.execute(sql, named_params! {":parent":parent,":child":child})?;
    }
    Ok(total)
}
pub(super) fn propagate(ctx: &Ctx) -> Result<()> {
    let db = ctx.db;
    let mut seen = HashSet::from([ctx.org.id]);
    let mut pending = VecDeque::from([ctx.org.id]);
    while let Some(parent) = pending.pop_front() {
        for row in rows(
            db,
            "SELECT DISTINCT t.org FROM rel_trunk t JOIN org_units u ON u.id=t.org
            WHERE t.inherit_from=? AND u.parent_id=t.inherit_from AND u.active=1",
            [parent],
        )? {
            let child = integer(&row["org"]).ok_or_else(Error::internal)?;
            if !seen.insert(child) {
                continue;
            }
            let changes = sync(db, parent, child)?;
            if changes != 0 {
                advance(db, child)?;
                ctx.audit().log(
                    db,
                    "releases.sync",
                    "release",
                    child,
                    "同步上级主干计划",
                    json!({"parent":parent,"updated":changes}),
                )?;
                pending.push_back(child);
            }
        }
    }
    Ok(())
}
fn catalog(ctx: &Ctx) -> Result<Value> {
    let db = ctx.db;
    let org = ctx.org.id;
    let parent=one(db,"SELECT p.id,p.name FROM org_units u JOIN org_units p ON p.id=u.parent_id WHERE u.id=? AND u.active=1 AND p.active=1",[org])?.unwrap_or_default();
    let local = rows(
        db,
        "SELECT code,name,inherit_from FROM rel_trunk WHERE org=? ORDER BY code",
        [org],
    )?;
    let available = rows(
        db,
        "SELECT code,name FROM rel_trunk WHERE org=? ORDER BY code",
        [integer(&parent["id"])],
    )?;
    Ok(json!({"parent":parent,"trunks":local,"available":available}))
}
fn inherit(ctx: &Ctx) -> Result<Value> {
    let db = ctx.db;
    let org = ctx.org.id;
    let info = catalog(ctx)?;
    let parent = ctx.body["parent"]
        .as_i64()
        .filter(|n| info["parent"]["id"] == *n)
        .ok_or_else(|| Error(409, "直属上级已变化，请刷新后重新选择".into()))?;
    let codes = ctx.body["codes"]
        .as_array()
        .ok_or_else(|| Error::bad("请选择直属上级的主干"))?
        .iter()
        .map(|v| v.as_str().ok_or_else(|| Error::bad("主干编码不正确")))
        .collect::<Result<BTreeSet<_>>>()?;
    db.execute("UPDATE rel_trunk SET inherit_from=NULL WHERE org=?", [org])?;
    for code in &codes {
        if db.execute("INSERT INTO rel_trunk(org,code,name,inherit_from,follow_name) SELECT ?1,code,name,?2,1 FROM rel_trunk
            WHERE org=?2 AND code=?3 ON CONFLICT(org,code) DO UPDATE SET inherit_from=excluded.inherit_from",params![org,parent,code])?!=1{
            return err(400,"只能选择直属上级的主干")
        }
    }
    let updated = sync(db, parent, org)?;
    Ok(json!({"codes":codes,"updated":updated}))
}
fn create(ctx: &Ctx) -> Result<Value> {
    let b = &ctx.body;
    let code = text(&b["code"]);
    let name = match text(&b["name"]) {
        "" => code,
        v => v,
    };
    if code.trim_matches([' ', '/']).is_empty() || code.contains(" / ") {
        return err(400, "请填写有效的主干编码");
    }
    if b.get("name").is_some_and(|n| !n.is_string())
        || [code, name]
            .iter()
            .any(|s| s.chars().count() > 160 || s.chars().any(|c| c < ' '))
    {
        return err(400, "主干编码和名称最长 160 字");
    }
    if ctx.db.execute(
        "INSERT INTO rel_trunk(org,code,name) VALUES(?,?,?) ON CONFLICT(org,code) DO NOTHING",
        params![ctx.org.id, code, name],
    )? == 0
    {
        return err(409, "本团队已有该主干编码");
    }
    Ok(json!({"code":code}))
}
pub(super) fn route(ctx: &Ctx, op: &str, serial: i64) -> Result<Value> {
    let db = ctx.db;
    ctx.a.require(db, "releases", "POST")?;
    ctx.a.require(db, "releases", "PATCH")?;
    if op == "trunks" {
        let mut out = catalog(ctx)?;
        out["serial"] = json!(serial);
        return Ok(out);
    }
    if ctx.body["serial"].as_i64() != Some(serial) {
        return err(409, "版本数据已更新，请刷新后重试");
    }
    let mut result = if op == "trunk" {
        create(ctx)?
    } else {
        inherit(ctx)?
    };
    advance(db, ctx.org.id)?;
    if op == "inherit" {
        propagate(ctx)?
    }
    ctx.audit().log(
        db,
        &format!("releases.{op}"),
        "release",
        ctx.org.id,
        "更新版本管理",
        result.clone(),
    )?;
    result["serial"] = json!(serial + 1);
    Ok(result)
}
