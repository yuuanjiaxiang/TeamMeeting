//! Account changes, profile synchronization and audit records share the request transaction.
use crate::{api::Ctx, auth, db::*, err, members, org::id, Error, Result};
use rusqlite::{params, Connection};
use serde_json::{json, Value};
use std::collections::HashSet;

pub fn protect(ctx: &Ctx, ids: &[i64]) -> Result<()> {
    if count(ctx.db,"SELECT count(*) FROM (SELECT user_id FROM atlas_authority UNION SELECT user_id FROM atlas_grants)
        WHERE user_id IN (SELECT value FROM json_each(?))",[json!(ids)])?>0 {
        ctx.a.root(ctx.db)?;
    }
    Ok(())
}

pub fn sync(db: &Connection, key: i64) -> Result<()> {
    let user=one(db,"SELECT display_name,active,CASE role WHEN 'admin' THEN '管理员' ELSE '团队成员' END AS title FROM users WHERE id=?",[key])?
        .ok_or_else(||Error(404,"用户不存在".into()))?;
    let name = text(&user["display_name"]);
    let active = user["active"] == 1;
    let title = text(&user["title"]);
    if let Some(row) = one(
        db,
        "SELECT id FROM members WHERE user_id=? ORDER BY id LIMIT 1",
        [key],
    )? {
        db.execute(
            "UPDATE members SET active=0 WHERE user_id=? AND id<>?",
            params![key, id(&row)],
        )?;
        db.execute(
            "UPDATE members SET name=?,title=coalesce(nullif(title,''),?),active=? WHERE id=?",
            params![name, title, active, id(&row)],
        )?;
    } else {
        db.execute("INSERT INTO members(user_id,name,avatar_url,title,responsibilities,tags,comment,created_at,active)
            VALUES(?,?,'',?,'','[]','',?,?)",params![key,name,title,now(),active])?;
    }
    Ok(())
}

fn valid_type(db: &Connection, key: &str, code: u16) -> Result<Value> {
    if matches!(key, "" | "guest") {
        return err(400, "请选择可分配的用户类型");
    }
    one(
        db,
        "SELECT name FROM user_types WHERE key=? AND active=1",
        [key],
    )?
    .ok_or_else(|| Error(code, "用户类型不存在".into()))
}

fn valid_unit(db: &Connection, key: i64, code: u16) -> Result<Value> {
    one(
        db,
        "SELECT name FROM org_units WHERE id=? AND active=1",
        [key],
    )?
    .ok_or_else(|| Error(code, "所属团队不存在".into()))
}

fn save(ctx: &Ctx, target: Option<i64>) -> Result<String> {
    let db = ctx.db;
    let b = &ctx.body;
    let password = b["password"].as_str().unwrap_or("");
    let old = if let Some(key) = target {
        protect(ctx, &[key])?;
        if password.is_empty()
            && ![
                "username",
                "employee_id",
                "display_name",
                "active",
                "role",
                "user_type",
                "org_unit_id",
                "team_reads",
            ]
            .iter()
            .any(|k| b.get(k).is_some())
        {
            return err(400, "没有可更新字段");
        }
        one(db,"SELECT username,employee_id,display_name,active,role,user_type,org_unit_id FROM users WHERE id=?",[key])?
            .ok_or_else(||Error(404,"用户不存在".into()))?
    } else {
        json!({"role":"user","active":1,"employee_id":b["username"],"display_name":b["username"]})
    };
    let field = |k: &str| b.get(k).unwrap_or(&old[k]);
    let username = text(field("username"));
    let employee = text(field("employee_id"));
    let display = text(field("display_name"));
    let role = text(field("role"));
    let kind = text(field("user_type"));
    let unit = integer(field("org_unit_id"));
    let active = match field("active") {
        v if v == true || v == 1 || v == "1" => true,
        v if v == false || v == 0 || v == "0" => false,
        _ => return err(400, "停用状态不正确"),
    };
    if username.is_empty()
        || display.is_empty()
        || (employee.is_empty() && (target.is_none() || b.get("employee_id").is_some()))
    {
        return err(400, "账号、工号和姓名不能为空");
    }
    if !matches!(role, "user" | "admin") {
        return err(400, "账号授权方式不正确");
    }
    if target == Some(ctx.a.uid()?)
        && (role != "admin" || !active)
        && auth::access(db, &ctx.a.user)?.0
    {
        return err(400, "不能停用或降级根管理员");
    }
    if target.is_none() || b.get("user_type").is_some() {
        valid_type(db, kind, 400)?;
    }
    if target.is_none() || b.get("org_unit_id").is_some() {
        valid_unit(
            db,
            unit.ok_or_else(|| Error::bad("所属团队参数不正确"))?,
            400,
        )?;
    }
    if count(
        db,
        "SELECT count(*) FROM users WHERE username=? AND id IS NOT ?",
        params![username, target],
    )? > 0
    {
        return err(400, "账号已存在");
    }
    if (target.is_none() || b.get("employee_id").is_some())
        && count(
            db,
            "SELECT count(*) FROM users WHERE lower(employee_id)=lower(?) AND id IS NOT ?",
            params![employee, target],
        )? > 0
    {
        return err(400, "工号已关联其他用户");
    }
    let (key, action, msg, details) = if let Some(key) = target {
        db.execute("UPDATE users SET username=?,employee_id=?,display_name=?,role=?,active=?,user_type=?,
            classification_pending=CASE WHEN ? THEN 0 ELSE classification_pending END,
            suggested_org_unit_id=CASE WHEN org_unit_id IS ? THEN suggested_org_unit_id END,org_unit_id=? WHERE id=?",
            params![username,field("employee_id").as_str().map(str::trim),display,role,active,kind,b.get("user_type").is_some(),unit,unit,key])?;
        if !password.is_empty() {
            let (salt, hash) = auth::hash(password)?;
            db.execute(
                "UPDATE users SET salt=?,password_hash=? WHERE id=?",
                params![salt, hash, key],
            )?;
        }
        if !active || !password.is_empty() {
            db.execute(
                "UPDATE auth_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
                params![now(), key],
            )?;
        }
        let fields = b
            .as_object()
            .ok_or_else(Error::internal)?
            .keys()
            .collect::<Vec<_>>();
        (key, "user.update", "用户已更新", json!({"fields":fields}))
    } else {
        let (salt, hash) = auth::hash(if password.is_empty() {
            "123456"
        } else {
            password
        })?;
        db.execute("INSERT INTO users(username,employee_id,salt,password_hash,display_name,role,user_type,org_unit_id,active,created_at)
            VALUES(?,?,?,?,?,?,?,?,1,?)",params![username,employee,salt,hash,display,role,kind,unit,now()])?;
        (
            db.last_insert_rowid(),
            "user.create",
            "用户已创建",
            json!({"username":username,"role":role,"user_type":kind}),
        )
    };
    crate::team_reads::save(ctx,key,unit)?;
    sync(db, key)?;
    ctx.audit().log(db, action, "user", key, msg, details)?;
    Ok(msg.into())
}

fn batch(ctx: &Ctx, action: &str, single: Option<i64>, out: &mut Value) -> Result<String> {
    let b = &ctx.body;
    let db = ctx.db;
    let uid = ctx.a.uid()?;
    let mut ids = vec![];
    if let Some(k) = single {
        ids.push(k)
    } else {
        let mut seen = HashSet::new();
        for raw in b["user_ids"]
            .as_array()
            .ok_or_else(|| Error::bad("批量用户列表格式不正确"))?
        {
            let k = integer(raw).ok_or_else(|| Error::bad("用户参数不正确"))?;
            if seen.insert(k) {
                ids.push(k);
            }
        }
    }
    let n = ids.len();
    if n == 0 {
        return err(400, "请至少选择一个账号");
    }
    if n > 200 && action != "bulk-org" {
        return err(400, "单次最多调整 200 个账号");
    }
    if action == "bulk-delete" && ids.contains(&uid) {
        return err(400, "不能删除当前登录账号");
    }
    protect(ctx, &ids)?;
    let selected = json!(ids);
    if action == "bulk-suggested-org" {
        let assignments=rows(db,"SELECT u.id AS user_id,u.display_name,u.suggested_org_unit_id AS org_unit_id,o.name AS org_unit_name
            FROM users u JOIN org_units o ON o.id=u.suggested_org_unit_id AND o.active=1
            WHERE u.active=1 AND u.id IN (SELECT value FROM json_each(?))",[&selected])?;
        let applied = assignments.len();
        if applied == 0 {
            return err(400, "所选账号没有可采用的 SSO 建议团队");
        }
        let mut skipped: HashSet<i64> = ids.into_iter().collect();
        for item in &assignments {
            let target = integer(&item["user_id"]).ok_or_else(Error::internal)?;
            skipped.remove(&target);
            db.execute(
                "UPDATE users SET org_unit_id=?,suggested_org_unit_id=NULL WHERE id=?",
                params![integer(&item["org_unit_id"]), target],
            )?;
        }
        ctx.audit().log(
            db,
            "user.bulk_suggested_org",
            "user",
            None,
            "批量采用 SSO 建议团队",
            json!({"assignments":assignments,"skipped_user_ids":skipped}),
        )?;
        out["applied"] = json!(applied);
        out["skipped"] = json!(n - applied);
        return Ok(format!("已采用 {applied} 个账号的 SSO 建议团队"));
    }
    let users=rows(db,"SELECT id,username,display_name,active FROM users WHERE id IN (SELECT value FROM json_each(?))",[&selected])?;
    if single.is_some() {
        if users.is_empty() {
            return err(404, "用户不存在");
        }
        if users[0]["active"] == 0 {
            return Ok("用户已删除".into());
        }
    }
    if users.len() != n || users.iter().any(|u| u["active"] != 1) {
        return err(400, "部分账号不存在或已停用，请刷新后重试");
    }
    let names = users
        .iter()
        .map(|u| text(&u["display_name"]))
        .collect::<Vec<_>>();
    let (event, label, meta, msg) = match action {
        "bulk-type" => {
            let key = text(&b["user_type"]);
            let kind = valid_type(db, key, 404)?;
            db.execute("UPDATE users SET user_type=?,classification_pending=0 WHERE id IN (SELECT value FROM json_each(?))",params![key,selected])?;
            for &user in &ids {
                sync(db, user)?;
            }
            (
                "user.bulk_type",
                "批量调整用户类型",
                json!({"user_ids":ids,"user_names":names,"user_type":key,"user_type_name":kind["name"]}),
                format!("已调整 {n} 个账号"),
            )
        }
        "bulk-org" => {
            let key = integer(&b["org_unit_id"]).ok_or_else(|| Error::bad("所属团队参数不正确"))?;
            let unit = valid_unit(db, key, 404)?;
            db.execute("UPDATE users SET org_unit_id=?,suggested_org_unit_id=NULL WHERE id IN (SELECT value FROM json_each(?))",params![key,selected])?;
            (
                "user.bulk_org",
                "批量调整所属团队",
                json!({"user_ids":ids,"org_unit_id":key,"org_unit_name":unit["name"]}),
                format!("已调整 {n} 个账号所属团队"),
            )
        }
        "bulk-delete" => {
            let stamp = now();
            for u in &users {
                let title = if text(&u["display_name"]).is_empty() {
                    text(&u["username"])
                } else {
                    text(&u["display_name"])
                };
                db.execute("INSERT INTO recycle_bin(entity_type,entity_id,title,payload,deleted_by,deleted_at,status)
                    VALUES('user',?,?,?,?,?,'deleted')",params![id(u),title,json!({"username":u["username"]}),uid,stamp])?;
            }
            db.execute(
                "UPDATE users SET active=0 WHERE id IN (SELECT value FROM json_each(?))",
                [&selected],
            )?;
            db.execute(
                "UPDATE members SET active=0 WHERE user_id IN (SELECT value FROM json_each(?))",
                [&selected],
            )?;
            db.execute("UPDATE auth_sessions SET revoked_at=? WHERE user_id IN (SELECT value FROM json_each(?)) AND revoked_at IS NULL",params![stamp,selected])?;
            if single.is_some() {
                ("user.delete", "用户已删除", json!({}), "用户已删除".into())
            } else {
                (
                    "user.bulk_delete",
                    "批量删除用户",
                    json!({"user_ids":ids,"user_names":names}),
                    format!("已删除 {n} 个账号"),
                )
            }
        }
        _ => return err(404, "接口不存在"),
    };
    ctx.audit().log(db, event, "user", single, label, meta)?;
    Ok(msg)
}

pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    ctx.a.admin()?;
    let mut out = json!({});
    let msg = match (ctx.call.method.as_str(), parts) {
        ("POST", ["users"]) => save(ctx, None)?,
        ("PATCH", ["users", action @ ("bulk-type" | "bulk-org" | "bulk-suggested-org")]) => {
            batch(ctx, action, None, &mut out)?
        }
        ("DELETE", ["users", "bulk-delete"]) => batch(ctx, "bulk-delete", None, &mut out)?,
        (method, ["users", raw]) => {
            let key = raw.parse().map_err(|_| Error::bad("用户参数不正确"))?;
            if method == "PATCH" {
                save(ctx, Some(key))?
            } else {
                batch(ctx, "bulk-delete", Some(key), &mut out)?
            }
        }
        _ => return err(404, "接口不存在"),
    };
    out["message"] = json!(msg);
    out["users"] = members::users(ctx, &["users"])?["users"].take();
    Ok(out)
}
