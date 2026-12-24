//! Guest access outside the home scope plus explicit module read grants.
//! A grant never changes the account's membership or normal organization scope.
use crate::{api::Ctx, db::*, err, org::{id, Org}, Error, Result};
use rusqlite::{params, Connection};
use serde_json::{json, Value};

const SCHEMA: &str = include_str!("../team_loop/team_reads.sql");

fn installed(db: &Connection) -> Result<bool> {
    Ok(count(db,"SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='team_read_grants'",[])? > 0)
}

pub fn attach(db: &Connection, users: &mut [Value]) -> Result<()> {
    let mut grants = std::collections::HashMap::<i64,Vec<Value>>::new();
    if installed(db)? {
        for grant in rows(db,"SELECT user_id,org_id,module FROM team_read_grants ORDER BY org_id,module",[])? {
            grants.entry(grant["user_id"].as_i64().unwrap_or_default()).or_default().push(grant);
        }
    }
    for user in users {
        user["team_reads"] = json!(grants.remove(&id(user)).unwrap_or_default());
    }
    Ok(())
}

pub fn save(ctx: &Ctx, key: i64, home: Option<i64>) -> Result<()> {
    let Some(raw) = ctx.body.get("team_reads") else {return Ok(())};
    ctx.a.admin()?;
    let grants = raw.as_array().ok_or_else(|| Error::bad("只读团队格式不正确"))?;
    if !grants.is_empty() && count(ctx.db,"SELECT COUNT(*) FROM users WHERE id=? AND role='user' AND active=1 AND classification_pending=0 AND user_type<>'guest'",[key])?==0 {
        return err(400,"请为已分类的普通成员设置只读团队");
    }
    ctx.db.execute_batch(SCHEMA)?;
    ctx.db.execute("DELETE FROM team_read_grants WHERE user_id=?",[key])?;
    for item in grants {
        let org = item["org_id"].as_i64().ok_or_else(|| Error::bad("只读团队编号不正确"))?;
        let module = text(&item["module"]);
        if Some(org)==home || !matches!(module,"members"|"releases")
            || count(ctx.db,"SELECT COUNT(*) FROM org_units WHERE id=? AND active=1",[org])?!=1 {
            return err(400,"只读授权仅限其他有效团队的成员和版本模块");
        }
        ctx.db.execute("INSERT OR IGNORE INTO team_read_grants(user_id,org_id,module) VALUES(?,?,?)",params![key,org,module])?;
    }
    ctx.audit().log(ctx.db,"user.team_reads","user",key,"调整跨团队只读授权",json!({"grants":raw}))?;
    Ok(())
}

pub fn granted(db: &Connection, user: &Value) -> Result<Vec<Value>> {
    if user["role"]!="user" || user["active"]!=1 || user["classification_pending"]!=0
        || user["user_type"]=="guest" || !installed(db)? {
        return Ok(vec![]);
    }
    rows(db,"SELECT g.org_id,g.module FROM team_read_grants g
        JOIN module_permissions p ON p.user_type_key=? AND p.module_key=g.module AND p.can_view=1
        WHERE g.user_id=? AND g.module IN ('members','releases') ORDER BY g.org_id,g.module",
        params![text(&user["user_type"]),id(user)])
}

pub fn allow(org: &Org, method: &str, module: &str) -> Result<()> {
    if org.selected["read_only"] == true {
        let key = if module=="forum" { "members" } else { module };
        if method!="GET" || !org.selected["read_modules"].as_array().is_some_and(|v|v.iter().any(|m|m==key)) {
            return err(403,"当前团队仅限查看已授权的模块");
        }
    }
    Ok(())
}
