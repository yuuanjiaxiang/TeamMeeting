//! The module catalog is shared with the compatibility backend. Map access is
//! always evaluated from the user's grants, independently of type permissions.
use crate::{api::Ctx, auth, db::*, err, Error, Result};
use rusqlite::{params, Connection};
use serde_json::{json, Value};
use std::sync::LazyLock;

pub static CATALOG: LazyLock<Vec<Value>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../team_loop/module_catalog.json")).expect("module catalog")
});
const ACTIONS: [&str; 4] = ["view", "create", "edit", "delete"];
const SCOPES: [(&str, &str); 4] = [
    ("members", "团队成员"),
    ("morning", "早例会跟踪"),
    ("rules", "红黑榜名单"),
    ("thanks", "Thank You 名单"),
];

fn modules() -> impl Iterator<Item = &'static Value> {
    CATALOG.iter().filter(|m| m["key"] != "team-maps")
}
fn enabled(v: &Value) -> bool {
    v == true || v == 1
}

fn scopes(old: &Value, raw: &Value) -> Value {
    let mut result = json!({});
    for (name, _) in SCOPES {
        let column = format!("include_in_{name}");
        let v = raw.get(name).or_else(|| old.get(&column));
        result[name] = json!(old["key"] != "guest" && v.is_none_or(enabled));
    }
    result
}
fn read_grants(db: &Connection, key: &str) -> Result<Value> {
    let mut result = json!({});
    for row in rows(
        db,
        "SELECT * FROM module_permissions WHERE user_type_key=? AND module_key<>'team-maps'",
        [key],
    )? {
        let k = text(&row["module_key"]);
        for a in ACTIONS {
            result[k][a] = json!(enabled(&row[format!("can_{a}")]))
        }
    }
    Ok(result)
}
fn names(db: &Connection, key: &str, limit: i64) -> Result<Vec<String>> {
    let mut q=db.prepare("SELECT display_name FROM users WHERE user_type=? AND active=1 ORDER BY display_name LIMIT ?")?;
    let names = q
        .query_map(params![key, limit], |r| r.get(0))?
        .collect::<rusqlite::Result<_>>()?;
    Ok(names)
}
fn list(db: &Connection) -> Result<Value> {
    let mut types=rows(db,"SELECT t.*,count(CASE WHEN u.active=1 THEN 1 END) AS user_count FROM user_types t
        LEFT JOIN users u ON u.user_type=t.key WHERE t.active=1 GROUP BY t.key ORDER BY t.key='guest',t.sort_order,t.key",[])?;
    for item in &mut types {
        let key = text(&item["key"]);
        let grants = read_grants(db, key)?;
        let assigned = names(db, key, 8)?;
        let mut visible = grants
            .as_object()
            .ok_or_else(Error::internal)?
            .iter()
            .filter(|(_, g)| g["view"] == true)
            .map(|(k, _)| k)
            .collect::<Vec<_>>();
        visible.sort_unstable();
        item["is_guest"] = json!(key == "guest");
        item["participation"] = scopes(item, &Value::Null);
        item["modules"] = json!(visible);
        item["permissions"] = grants;
        item["assigned_users"] = json!(assigned);
    }
    Ok(json!({"types":types,"modules":modules().collect::<Vec<_>>()}))
}
fn normalize(key: &str, b: &Value) -> Result<Value> {
    let raw = &b["permissions"];
    if !raw.is_null() && !raw.is_object() {
        return err(400, "操作权限格式不正确");
    }
    if raw.is_null() && !b["modules"].is_null() && !b["modules"].is_array() {
        return err(400, "模块权限格式不正确");
    }
    let guest = key == "guest";
    let mut result = json!({});
    let mut visible = false;
    for m in CATALOG.iter() {
        let k = text(&m["key"]);
        let all = raw.is_null()
            && b["modules"]
                .as_array()
                .is_some_and(|items| items.iter().any(|v| v == k));
        let allowed = k != "team-maps" && !(guest && k == "dashboard");
        let mut view = false;
        for a in ACTIONS {
            let flag = allowed && (all || enabled(&raw[k][a]));
            result[k][a] = json!(flag && !guest);
            view |= flag;
        }
        visible |= view;
        result[k]["view"] = json!(view);
    }
    if guest && !visible {
        return err(400, "访客至少需要保留一个可查看模块");
    }
    Ok(result)
}
fn write_grants(db: &Connection, key: &str, perms: &Value) -> Result<()> {
    db.execute(
        "DELETE FROM module_permissions WHERE user_type_key=?",
        [key],
    )?;
    let mut q=db.prepare("INSERT INTO module_permissions(user_type_key,module_key,can_view,can_create,can_edit,can_delete,updated_at)
        VALUES(?,?,?,?,?,?,?)")?;
    let stamp = now();
    for module in CATALOG.iter() {
        let k = text(&module["key"]);
        let grant = |a: &str| k != "team-maps" && enabled(&perms[k][a]);
        q.execute(params![
            key,
            k,
            grant("view"),
            grant("create"),
            grant("edit"),
            grant("delete"),
            stamp
        ])?;
    }
    Ok(())
}
fn impact(db: &Connection, old: &Value, after: &Value, participation: &Value) -> Result<Value> {
    let key = text(&old["key"]);
    let before = read_grants(db, key)?;
    let mut changed = vec![];
    for m in modules() {
        let k = text(&m["key"]);
        for a in ACTIONS {
            if enabled(&before[k][a]) != enabled(&after[k][a]) {
                changed.push(
                    json!({"module":k,"module_name":m["name"],"action":a,"enabled":after[k][a]}),
                )
            }
        }
    }
    let mut diff = vec![];
    for (scope, label) in SCOPES {
        if enabled(&old[format!("include_in_{scope}")]) != enabled(&participation[scope]) {
            diff.push(json!({"scope":scope,"name":label,"enabled":participation[scope]}))
        }
    }
    let n = count(
        db,
        "SELECT count(*) FROM users WHERE user_type=? AND active=1",
        [key],
    )?;
    Ok(
        json!({"user_type":key,"version":old["version"],"affected_count":n,"affected_users":names(db,key,12)?,
        "changed":changed,"participation_changed":diff}),
    )
}
fn labels<'a>(db: &Connection, b: &'a Value, old: &'a Value) -> Result<(&'a str, &'a str)> {
    let key = text(&old["key"]);
    if key == "guest" {
        return Ok((text(&old["name"]), text(&old["description"])));
    }
    let name = if text(&b["name"]).is_empty() {
        text(&old["name"])
    } else {
        text(&b["name"])
    };
    let description = text(b.get("description").unwrap_or(&old["description"]));
    if name.is_empty() {
        return err(400, "用户类型名称不能为空");
    }
    if name.chars().count() > 30 || description.chars().count() > 200 {
        return err(400, "用户类型名称或说明过长");
    }
    if count(
        db,
        "SELECT count(*) FROM user_types WHERE active=1 AND lower(name)=lower(?) AND key<>?",
        params![name, key],
    )? > 0
    {
        return err(400, "用户类型名称已存在");
    }
    Ok((name, description))
}

fn create(ctx: &Ctx) -> Result<()> {
    let db = ctx.db;
    let b = &ctx.body;
    let (name, description) = labels(db, b, &Value::Null)?;
    let source = text(&b["copy_from"]);
    let old = if !source.is_empty() {
        one(
            db,
            "SELECT * FROM user_types WHERE key=? AND active=1",
            [source],
        )?
        .ok_or_else(|| Error::bad("复制来源用户类型不存在"))?
    } else {
        Value::Null
    };
    let p = scopes(&old, &Value::Null);
    let key: String = db.query_row("SELECT 'type_'||lower(hex(randomblob(5)))", [], |r| {
        r.get(0)
    })?;
    db.execute("INSERT INTO user_types(key,name,description,sort_order,locked,active,
        include_in_members,include_in_morning,include_in_rules,include_in_thanks,created_at)
        VALUES(?,?,?,(SELECT coalesce(max(sort_order),0)+10 FROM user_types WHERE key<>'guest'),0,1,?,?,?,?,?)",
        params![key,name,description,enabled(&p["members"]),enabled(&p["morning"]),enabled(&p["rules"]),enabled(&p["thanks"]),now()])?;
    write_grants(db, &key, &read_grants(db, source)?)?;
    ctx.audit().log(
        db,
        "user_type.create",
        "user_type",
        None,
        "用户类型已创建",
        json!({"user_type":key,"name":name,"copy_from":source}),
    )
}

fn delete(ctx: &Ctx, key: &str, old: &Value) -> Result<()> {
    let db = ctx.db;
    if key == "guest" {
        return err(400, "访客权限模板不能删除");
    }
    let assigned = names(db, key, 4)?;
    if !assigned.is_empty() {
        return err(
            400,
            format!(
                "该类型仍有用户 {}，请先将这些用户调整到其他类型",
                assigned.join("、")
            ),
        );
    }
    if count(
        db,
        "SELECT count(*) FROM user_types WHERE active=1 AND key NOT IN (?,'guest')",
        [key],
    )? == 0
    {
        return err(400, "至少保留一个可分配的用户类型，请先新增替代类型");
    }
    db.execute(
        "DELETE FROM module_permissions WHERE user_type_key=?",
        [key],
    )?;
    db.execute("UPDATE user_types SET active=0,locked=0 WHERE key=?", [key])?;
    ctx.audit().log(
        db,
        "user_type.delete",
        "user_type",
        None,
        "用户类型已删除",
        json!({"user_type":key,"name":old["name"]}),
    )
}

pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    ctx.a.admin()?;
    let db = ctx.db;
    let b = &ctx.body;
    let old = |key: &str| {
        one(
            db,
            "SELECT * FROM user_types WHERE key=? AND active=1",
            [key],
        )?
        .ok_or_else(|| Error(404, "用户类型不存在".into()))
    };
    let message = match (ctx.call.method.as_str(), parts) {
        ("GET", ["user-types"]) => return list(db),
        ("POST", ["user-types"]) => {
            create(ctx)?;
            "用户类型已创建"
        }
        ("DELETE", ["user-types", key]) => {
            delete(ctx, key, &old(key)?)?;
            "用户类型已删除"
        }
        ("POST", ["user-types", key, "impact"]) | ("PATCH", ["user-types", key, "permissions"]) => {
            let info = old(key)?;
            let grants = normalize(key, b)?;
            let p = scopes(&info, &b["participation"]);
            if ctx.call.method == "POST" {
                return impact(db, &info, &grants, &p);
            }
            let expected = &b["expected_version"];
            if !expected.is_null() && integer(expected) != integer(&info["version"]) {
                return err(409, "该用户类型刚刚被其他管理员修改，请刷新后核对最新权限");
            }
            let (name, description) = labels(db, b, &info)?;
            if db.execute("UPDATE user_types SET name=?,description=?,include_in_members=?,include_in_morning=?,include_in_rules=?,
                include_in_thanks=?,version=version+1 WHERE key=? AND version=?",
                params![name,description,enabled(&p["members"]),enabled(&p["morning"]),enabled(&p["rules"]),enabled(&p["thanks"]),key,integer(&info["version"])])?!=1{
                return err(409,"该用户类型刚刚被其他管理员修改，请刷新后重试")
            }
            write_grants(db, key, &grants)?;
            ctx.audit().log(
                db,
                "user_type.permissions",
                "user_type",
                None,
                "用户类型权限与参与范围已更新",
                json!({"user_type":key,"permissions":grants,"participation":p}),
            )?;
            "用户类型权限已更新"
        }
        _ => return err(404, "接口不存在"),
    };
    let mut out = list(db)?;
    if ctx.call.method == "PATCH" {
        out["permissions"] = auth::identity(db, &ctx.a.user, ctx.call)?["permissions"].take()
    }
    out["message"] = json!(message);
    Ok(out)
}
