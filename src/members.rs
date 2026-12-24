use crate::{api::Ctx, db::*, err, org::id, Error, Result};
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::HashSet;

pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    let source="FROM members m JOIN users u ON u.id=m.user_id LEFT JOIN user_types t ON t.key=u.user_type
        WHERE m.active=1 AND u.active=1 AND COALESCE(t.include_in_members,1)=1 AND u.org_unit_id IN (SELECT value FROM json_each(?))";
    let scope = json!(ctx.org.visible);
    let mut out = json!({});
    if parts == ["members", "order"] && ctx.call.method == "PATCH" {
        ctx.a.admin()?;
        let ids = ctx.body["member_ids"]
            .as_array()
            .ok_or_else(|| Error::bad("成员排序格式不正确"))?
            .iter()
            .map(|v| integer(v).ok_or_else(|| Error::bad("成员排序包含无效成员")))
            .collect::<Result<Vec<_>>>()?;
        let current = rows(ctx.db, &format!("SELECT m.id {source}"), [&scope])?;
        if ids.len() != current.len()
            || ids.iter().copied().collect::<HashSet<_>>() != current.iter().map(id).collect()
        {
            return err(400, "成员排序列表与当前团队成员不一致，请刷新后重试");
        }
        for (pos, mid) in ids.iter().enumerate() {
            ctx.db.execute(
                "UPDATE members SET sort_order=? WHERE id=?",
                params![pos + 1, mid],
            )?;
        }
        ctx.audit().log(
            ctx.db,
            "member.order",
            "member",
            None,
            "团队成员卡片顺序已更新",
            json!({"member_ids":ids}),
        )?;
        out["message"] = json!("成员顺序已更新");
    }
    if ctx.call.method != "GET" && parts != ["members", "order"] {
        out["message"] = json!(save(ctx, parts)?);
    }
    let mut list = rows(
        ctx.db,
        &format!(
            "SELECT m.*,u.display_name AS linked_user,u.username AS account {source}
        ORDER BY CASE WHEN m.sort_order=0 THEN m.id ELSE m.sort_order END,m.id"
        ),
        [&scope],
    )?;
    decode_fields(&mut list, &["tags", "skills", "machine_scope"]);
    let posts = rows(
        ctx.db,
        &format!(
            "SELECT p.*,a.display_name FROM member_posts p JOIN users a ON a.id=p.user_id
        WHERE p.member_id IN (SELECT m.id {source}) ORDER BY p.created_at DESC"
        ),
        [&scope],
    )?;
    let mut grouped = std::collections::HashMap::new();
    for p in posts {
        grouped
            .entry(p["member_id"].as_i64().unwrap_or(0))
            .or_insert_with(Vec::new)
            .push(p);
    }
    for v in &mut list {
        v["posts"] = json!(grouped.remove(&id(v)).unwrap_or_default());
    }
    out["members"] = Value::Array(list);
    Ok(out)
}

pub fn users(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    ctx.a.admin()?;
    if parts.len() > 1 {
        return Ok(json!({"users":ctx.org.users(ctx.db,"coordination")?}));
    }
    let mut users=rows(ctx.db,"SELECT u.id,u.username,u.employee_id,u.display_name,u.role,u.user_type,u.auth_source,
         u.classification_pending,u.suggested_org_unit_id,u.sso_groups_json AS sso_groups,u.sso_last_login_at,
         suggested.name AS suggested_org_unit_name,coalesce(t.name,u.user_type) AS user_type_name,
         coalesce(t.include_in_members,1) AS eligible_members,coalesce(t.include_in_morning,1) AS eligible_morning,
         coalesce(t.include_in_rules,1) AS eligible_rules,coalesce(t.include_in_thanks,1) AS eligible_thanks,
         u.org_unit_id,o.name AS org_unit_name,u.active,u.created_at FROM users u LEFT JOIN user_types t ON t.key=u.user_type
         LEFT JOIN org_units o ON o.id=u.org_unit_id LEFT JOIN org_units suggested ON suggested.id=u.suggested_org_unit_id
         WHERE u.active=1 ORDER BY u.id",[])?;
    decode_fields(&mut users, &["sso_groups"]);
    crate::team_reads::attach(ctx.db,&mut users)?;
    Ok(json!({"users":users}))
}
fn tags(v: &Value) -> Value {
    if v.is_array() {
        return v.clone();
    }
    json!(text(v)
        .split([',', '，'])
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>())
}
fn save(ctx: &Ctx, parts: &[&str]) -> Result<&'static str> {
    let uid = ctx.a.uid()?;
    let db = ctx.db;
    let b = &ctx.body;
    if parts.len() == 1 {
        ctx.a.admin()?;
        let name = text(&b["name"]);
        if name.is_empty() {
            return err(400, "成员姓名不能为空");
        }
        db.execute("INSERT INTO members(user_id,name,avatar_url,title,responsibilities,tags,comment,created_at) VALUES(?,?,?,?,?,?,?,?)",
           params![integer(&b["user_id"]),name,text(&b["avatar_url"]),text(&b["title"]),text(&b["responsibilities"]),tags(&b["tags"]),text(&b["comment"]),now()])?;
        return Ok("成员档案已创建");
    }
    let key = parts[1]
        .parse::<i64>()
        .map_err(|_| Error::bad("成员编号无效"))?;
    let member=one(db,"SELECT m.user_id FROM members m JOIN users u ON u.id=m.user_id LEFT JOIN user_types t ON t.key=u.user_type
        WHERE m.id=? AND m.active=1 AND u.active=1 AND coalesce(t.include_in_members,1)=1 AND u.org_unit_id IN (SELECT value FROM json_each(?))",
        params![key,json!(ctx.org.visible)])?.ok_or_else(||Error(404,"成员不存在".into()))?;
    if parts.len() == 3 {
        let content = text(&b["content"]);
        if content.is_empty() {
            return err(400, "内容不能为空");
        }
        let kind = if b["kind"] == "roast" {
            "roast"
        } else {
            "comment"
        };
        db.execute(
            "INSERT INTO member_posts(member_id,user_id,kind,content,created_at) VALUES(?,?,?,?,?)",
            params![key, uid, kind, content, now()],
        )?;
        return Ok("已发布");
    }
    if ctx.a.user["role"] != "admin"
        && (member["user_id"] != uid
            || (b.get("user_id").is_some() && integer(&b["user_id"]) != Some(uid)))
    {
        return err(403, "无权修改该成员档案");
    }
    let mut changed = vec![];
    for k in [
        "name",
        "avatar_url",
        "title",
        "responsibilities",
        "comment",
        "user_id",
        "expertise",
        "backup_owner",
        "contact",
        "tags",
        "skills",
        "machine_scope",
    ] {
        let Some(v) = b.get(k) else {
            continue;
        };
        let sql = format!("UPDATE members SET {k}=? WHERE id=?");
        match k {
            "tags" | "skills" | "machine_scope" => db.execute(&sql, params![tags(v), key])?,
            "user_id" => db.execute(&sql, params![integer(v), key])?,
            "name" if text(v).is_empty() => return err(400, "成员姓名不能为空"),
            _ => db.execute(&sql, params![text(v), key])?,
        };
        changed.push(k);
    }
    if changed.is_empty() {
        return err(400, "没有可更新字段");
    }
    if let Some(name) = b.get("name") {
        db.execute(
            "UPDATE users SET display_name=? WHERE id=?",
            params![text(name), integer(&member["user_id"])],
        )?;
    }
    ctx.audit().log(
        db,
        "member.update",
        "member",
        key,
        "成员画像已更新",
        json!({"fields":changed}),
    )?;
    Ok("成员档案已更新")
}
