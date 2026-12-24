//! Shared links are module-scoped. Opening a link records a single click.
use crate::{api::Ctx, auth::Actor, db::*, err, Call, Error, Result};
use axum::{body::Body, response::Response};
use rusqlite::{params, Connection, TransactionBehavior};
use serde_json::{json, Value};

pub fn open(db: &mut Connection, call: &Call, raw: &str) -> Result<Response> {
    let key = raw.parse::<i64>().map_err(|_| Error::bad("链接编号无效"))?;
    let actor = Actor::load(db, call)?;
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let org = crate::org::Org::load(&tx, &actor.user, call.q("org"))?;
    if org.selected["read_only"] == true {
        crate::team_reads::allow(&org, "GET", "links")?;
    } else {
        actor.require(&tx, "links", "GET")?;
    }
    let link = one(
        &tx,
        "SELECT url,invalid FROM links WHERE id=? AND deleted_at IS NULL",
        [key],
    )?
    .ok_or_else(|| Error(404, "链接不存在".into()))?;
    if link["invalid"] == 1 {
        return err(410, "链接已标记失效，已阻止打开");
    }
    let url = text(&link["url"]);
    let reply = Response::builder()
        .status(302)
        .header("location", url)
        .body(Body::empty())
        .map_err(|_| Error::bad("链接地址无效"))?;
    tx.execute(
        "UPDATE links SET click_count=coalesce(click_count,0)+1, last_clicked_at=? WHERE id=?",
        params![now(), key],
    )?;
    tx.commit()?;
    Ok(reply)
}
fn items(v: &Value) -> Value {
    match v {
        Value::Array(values) => json!(values
            .iter()
            .map(text)
            .filter(|s| !s.is_empty())
            .collect::<Vec<_>>()),
        _ => json!(text(v)
            .split([',', '，'])
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .collect::<Vec<_>>()),
    }
}
fn checked(v: &Value) -> i64 {
    i64::from(
        v == true || v == 1 || matches!(text(v), "1" | "true" | "on" | "yes" | "置顶" | "失效"),
    )
}
pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    let db = ctx.db;
    let b = &ctx.body;
    let mut out = json!({});
    if parts[0] == "link-categories" {
        if ctx.call.method == "POST" {
            ctx.a.admin()?;
            let name = text(&b["name"]);
            if name.is_empty() {
                return err(400, "分类名称不能为空");
            }
            db.execute("INSERT INTO link_categories(name,sort_order,active,created_at) VALUES(?,?,1,?) ON CONFLICT(name) DO UPDATE SET active=1",
              params![name,integer(&b["sort_order"]).unwrap_or(0),now()])?;
            let key = count(db, "SELECT id FROM link_categories WHERE name=?", [name])?;
            ctx.audit().log(
                db,
                "link_category.upsert",
                "link_category",
                key,
                "链接分类已保存",
                json!({"name":name}),
            )?;
            out["message"] = json!("链接分类已保存");
        }
        out["categories"] = json!(rows(
            db,
            "SELECT * FROM link_categories WHERE active=1 ORDER BY sort_order,id",
            []
        )?);
        return Ok(out);
    }
    if ctx.call.method != "GET" {
        let uid = ctx.a.uid()?;
        let creating = ctx.call.method == "POST";
        let mut key = 0;
        let mut link = json!({});
        if let Some(raw) = parts.get(1) {
            key = raw.parse().map_err(|_| Error::bad("链接编号无效"))?;
            link = one(
                db,
                "SELECT * FROM links WHERE id=? AND deleted_at IS NULL",
                [key],
            )?
            .ok_or_else(|| Error(404, "链接不存在".into()))?;
        }
        let (op, msg) = if ctx.call.method == "DELETE" {
            db.execute(
                "UPDATE links SET deleted_at=?,deleted_by=? WHERE id=?",
                params![now(), uid, key],
            )?;
            db.execute("INSERT INTO recycle_bin(entity_type,entity_id,title,payload,deleted_by,deleted_at,status) VALUES('link',?,?,?,?,?,'deleted')",
                params![key,text(&link["title"]),json!({"url":link["url"]}),uid,now()])?;
            ("delete", "链接已移入回收站")
        } else {
            let mut changed = false;
            for field in [
                "title",
                "url",
                "category",
                "description",
                "machine_scope",
                "process_tags",
                "invalid",
                "pinned",
                "quality_note",
            ] {
                if let Some(v) = b.get(field) {
                    if matches!(field, "invalid" | "pinned" | "quality_note") {
                        if creating {
                            continue;
                        }
                        ctx.a.admin()?;
                    }
                    changed = true;
                    link[field] = v.clone();
                } else if matches!(field, "machine_scope" | "process_tags") {
                    link[field] = parse(&link[field]);
                }
            }
            if text(&link["title"]).is_empty() || text(&link["url"]).is_empty() {
                return err(400, "链接名称和地址不能为空");
            }
            if !changed {
                return err(400, "没有可更新字段");
            }
            if creating && text(&link["category"]).is_empty() {
                link["category"]=one(db,"SELECT name FROM link_categories WHERE active=1 ORDER BY sort_order,id LIMIT 1",[])?
                    .map_or_else(||json!("通用"),|x|x["name"].clone());
            }
            let title = text(&link["title"]);
            let url = text(&link["url"]);
            let category = text(&link["category"]);
            let description = text(&link["description"]);
            let scope = items(&link["machine_scope"]);
            let tags = items(&link["process_tags"]);
            if creating {
                db.execute("INSERT INTO links(title,url,category,description,machine_scope,process_tags,pinned,invalid,quality_note,created_by,created_at) VALUES(?,?,?,?,?,?,0,0,'',?,?)",
                  params![title,url,category,description,scope,tags,uid,now()])?;
                key = db.last_insert_rowid();
                ("create", "链接已归档")
            } else {
                db.execute("UPDATE links SET title=?,url=?,category=?,description=?,machine_scope=?,process_tags=?,pinned=?,invalid=?,quality_note=? WHERE id=?",
                   params![title,url,category,description,scope,tags,checked(&link["pinned"]),checked(&link["invalid"]),text(&link["quality_note"]),key])?;
                ("update", "链接已更新")
            }
        };
        ctx.audit().log(
            db,
            &format!("link.{op}"),
            "link",
            key,
            msg,
            json!({"title":link["title"],"category":link["category"]}),
        )?;
        out["message"] = json!(msg);
    }
    let mut links=rows(db,"SELECT l.*,u.display_name AS creator FROM links l LEFT JOIN users u ON u.id=l.created_by
        WHERE l.deleted_at IS NULL ORDER BY l.invalid,l.pinned DESC,coalesce(l.click_count,0) DESC,coalesce(l.last_clicked_at,'') DESC,l.title",[])?;
    decode_fields(&mut links, &["machine_scope", "process_tags"]);
    out["links"] = json!(links);
    Ok(out)
}
