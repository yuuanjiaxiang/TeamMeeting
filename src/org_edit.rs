//! Only the root administrator may move an organization: moving it changes
//! the subtree of map permissions and ends the former trunk subscription.
use crate::{api::Ctx, db::*, err, org, Error, Result};
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::HashSet;
use std::sync::LazyLock;
static BAD_SLUG: LazyLock<regex::Regex> =
    LazyLock::new(|| regex::Regex::new("[^a-z0-9-]+").unwrap());

fn groups(raw: &Value) -> Result<Value> {
    let input = if let Some(s) = raw.as_str() {
        match parse(raw) {
            v @ Value::Array(_) => v,
            _ => json!(s.split([',', ';', '\n']).collect::<Vec<_>>()),
        }
    } else if raw.is_null() {
        json!([])
    } else {
        raw.clone()
    };
    let mut used = HashSet::new();
    let mut output = vec![];
    for item in input
        .as_array()
        .ok_or_else(|| Error::bad("SSO 群组格式不正确"))?
    {
        let value = text(item).chars().take(160).collect::<String>();
        if !value.is_empty() && used.insert(value.to_lowercase()) {
            output.push(value)
        }
    }
    Ok(json!(output))
}
fn remove(ctx: &Ctx, key: i64, old: &Value) -> Result<()> {
    let db = ctx.db;
    if count(
        db,
        "SELECT count(*) FROM org_units WHERE parent_id=? AND active=1",
        [key],
    )? > 0
    {
        return err(400, "该团队仍有下级，请先迁移或删除下级团队");
    }
    if count(
        db,
        "SELECT count(*) FROM users WHERE org_unit_id=? AND active=1",
        [key],
    )? > 0
    {
        return err(400, "该团队仍有用户，请先迁移用户");
    }
    if old["parent_id"].is_null()
        && count(
            db,
            "SELECT count(*) FROM org_units WHERE parent_id IS NULL AND active=1",
            [],
        )? <= 1
    {
        return err(400, "至少需要保留一个根团队");
    }
    db.execute(
        "UPDATE org_units SET active=0,updated_at=? WHERE id=?",
        params![now(), key],
    )?;
    Ok(())
}
fn save(ctx: &Ctx, key: Option<i64>, old: &Value) -> Result<i64> {
    let field = |k: &str| ctx.body.get(k).unwrap_or(&old[k]);
    let name = text(field("name"));
    if name.is_empty() || name.chars().count() > 60 {
        return err(400, "团队名称必填且最多 60 字");
    }
    let raw = match text(field("slug")) {
        "" => name,
        s => s,
    }
    .to_lowercase();
    let normalized = BAD_SLUG.replace_all(&raw, "-");
    let slug = normalized.trim_matches('-');
    if slug.is_empty() || slug.len() > 48 {
        return err(400, "团队路由只能使用 1 至 48 位小写字母、数字和短横线");
    }
    let mode = match text(field("visibility_mode")) {
        "" => "unit",
        s => s,
    }
    .to_lowercase();
    if !matches!(mode.as_str(), "unit" | "all" | "subtree") {
        return err(400, "团队可见范围不正确");
    }
    let kind = match text(field("default_user_type")) {
        "" => "default",
        s => s,
    };
    let db = ctx.db;
    if count(
        db,
        "SELECT count(*) FROM user_types WHERE key=? AND key<>'guest' AND active=1",
        [kind],
    )? == 0
    {
        return err(400, "默认用户类型不存在");
    }
    let parent = match field("parent_id") {
        v if v.is_null() || v == "" => None,
        v => Some(integer(v).ok_or_else(|| Error::bad("上级团队参数不正确"))?),
    };
    if let Some(p) = parent {
        if count(
            db,
            "SELECT count(*) FROM org_units WHERE id=? AND active=1",
            [p],
        )? == 0
        {
            return err(400, "上级团队不存在");
        }
        if let Some(key) = key {
            if count(db,"WITH RECURSIVE descendants(id) AS (SELECT ? UNION SELECT o.id FROM org_units o JOIN descendants d ON o.parent_id=d.id WHERE o.active=1)
                SELECT count(*) FROM descendants WHERE id=?",[key,p])?>0{return err(400,"不能将团队移动到自身或自己的下级")}
        }
    }
    if count(db,"SELECT count(*) FROM org_units WHERE parent_id IS ? AND slug=? AND active=1 AND id<>coalesce(?,0)",params![parent,slug,key])?>0{
        return err(400,"同一上级下已存在相同团队路由")
    }
    let groups = groups(field("sso_groups"))?;
    let sort = integer(field("sort_order")).unwrap_or_default();
    let stamp = now();
    if let Some(key) = key {
        if parent != integer(&old["parent_id"]) {
            ctx.a.root(db)?;
            crate::releases::detach(db, key)?;
        }
        db.execute("UPDATE org_units SET name=?,slug=?,parent_id=?,visibility_mode=?,default_user_type=?,sso_groups=?,sort_order=?,updated_at=? WHERE id=?",
            params![name,slug,parent,mode,kind,groups,sort,stamp,key])?;
        Ok(key)
    } else {
        db.execute("INSERT INTO org_units(name,slug,parent_id,visibility_mode,default_user_type,sso_groups,sort_order,active,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,1,?,?)",params![name,slug,parent,mode,kind,groups,sort,stamp,stamp])?;
        Ok(db.last_insert_rowid())
    }
}
pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    ctx.a.admin()?;
    let key = parts
        .get(1)
        .map(|s| s.parse::<i64>().map_err(|_| Error::bad("团队编号无效")))
        .transpose()?;
    let old = if let Some(k) = key {
        one(
            ctx.db,
            "SELECT * FROM org_units WHERE id=? AND active=1",
            [k],
        )?
        .ok_or_else(|| Error(404, "团队层级不存在".into()))?
    } else {
        Value::Null
    };
    let (action, key, msg) = match (ctx.call.method.as_str(), key) {
        ("DELETE", Some(k)) => {
            remove(ctx, k, &old)?;
            ("org_unit.delete", k, "团队层级已删除")
        }
        ("PATCH", Some(_)) => ("org_unit.update", save(ctx, key, &old)?, "团队层级已更新"),
        ("POST", None) => ("org_unit.create", save(ctx, None, &old)?, "团队层级已创建"),
        _ => return err(404, "团队接口不存在"),
    };
    ctx.audit().log(
        ctx.db,
        action,
        "org_unit",
        key,
        msg,
        json!({"name":ctx.body.get("name").unwrap_or(&old["name"])}),
    )?;
    Ok(json!({"message":msg,"units":org::units(ctx.db,false)?}))
}
