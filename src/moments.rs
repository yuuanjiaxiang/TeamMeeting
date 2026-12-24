use crate::{
    api::Ctx,
    auth::Actor,
    db::*,
    err,
    org::{id, Org},
    Call, Error, Result,
};
use axum::{body::Body, response::Response};
use base64::{engine::general_purpose::STANDARD, Engine};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};

pub fn image(db: &Connection, c: &Call, a: &Actor, key: &str) -> Result<Response> {
    let key = key.parse::<i64>().map_err(|_| Error::bad("图片编号错误"))?;
    let org = Org::load(
        db,
        &a.user,
        if c.q("org").is_empty() {
            c.header("x-team-org-path")
        } else {
            c.q("org")
        },
    )?;
    crate::team_reads::allow(&org, "GET", "moments")?;
    if org.selected["read_only"] != true { a.require(db, "moments", "GET")?; }
    let legacy = c.q("org").is_empty() && c.header("x-team-org-path").is_empty();
    let allowed = if legacy {
        json!(org.accessible.iter().map(id).collect::<Vec<_>>())
    } else {
        json!([org.id])
    };
    let (mime, bytes): (String, Vec<u8>) = db
        .query_row(
            "SELECT i.mime_type,i.image_data FROM team_moment_images i
        JOIN team_moments m ON i.moment_id=m.id WHERE i.id=? AND m.deleted_at IS NULL
        AND m.org_unit_id IN (SELECT value FROM json_each(?))",
            params![key, allowed],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?
        .ok_or_else(|| Error(404, "图片不存在".into()))?;
    Response::builder()
        .header("content-type", mime)
        .header(
            "content-disposition",
            format!("inline; filename=\"moment-{key}\""),
        )
        .header("pragma", "no-cache")
        .header(
            "cache-control",
            "no-store, no-cache, must-revalidate, max-age=0",
        )
        .header("content-security-policy", "default-src 'none'; sandbox")
        .body(Body::from(bytes))
        .map_err(|_| Error::internal())
}
fn list(ctx: &Ctx) -> Result<Vec<Value>> {
    let org = &ctx.org;
    let year = ctx.call.q("year");
    let keyword = ctx.call.q("keyword").trim();
    if !(year.is_empty() || year.len() == 4 && year.bytes().all(|c| c.is_ascii_digit())) {
        return err(400, "年份格式不正确");
    }
    if keyword.chars().count() > 80 {
        return err(400, "搜索关键词最多 80 字");
    }
    let mut list=rows(ctx.db,"SELECT m.id,m.org_unit_id,m.title,m.story,m.category,m.event_date,m.created_by,
        m.created_at,m.updated_at,u.display_name AS created_by_name,o.name AS org_unit_name FROM team_moments m
        JOIN users u ON u.id=m.created_by LEFT JOIN org_units o ON o.id=m.org_unit_id WHERE m.deleted_at IS NULL
        AND m.org_unit_id=?1 AND (?2='' OR substr(m.event_date,1,4)=?2)
        AND (?3='%%' OR m.title LIKE ?3 OR m.story LIKE ?3 OR o.name LIKE ?3 OR u.display_name LIKE ?3)
        ORDER BY m.event_date DESC,m.id DESC LIMIT 300",params![org.id,year,format!("%{keyword}%")])?;
    let images = rows(
        ctx.db,
        "SELECT id,moment_id,filename,mime_type,sort_order,created_at FROM team_moment_images WHERE
       moment_id IN (SELECT value FROM json_each(?)) ORDER BY moment_id,sort_order,id",
        [json!(list.iter().map(id).collect::<Vec<_>>())],
    )?;
    let mut grouped = HashMap::new();
    for mut img in images {
        let version: String = text(&img["created_at"])
            .chars()
            .filter(char::is_ascii_digit)
            .collect();
        let rowid = id(&img);
        let q = form_urlencoded::Serializer::new(String::new())
            .append_pair("org", text(&org.selected["path"]))
            .append_pair("v", &version)
            .finish();
        img["url"] = json!(format!("/api/team-moment-images/{rowid}?{q}"));
        grouped
            .entry(integer(&img["moment_id"]).unwrap_or_default())
            .or_insert_with(Vec::new)
            .push(img);
    }
    for item in &mut list {
        item["images"] = Value::Array(grouped.remove(&id(item)).unwrap_or_default());
        item["inherited"] = json!(false);
        item["mine"] = json!(item["created_by"] == ctx.a.user["id"]);
    }
    Ok(list)
}
fn decode(v: &Value, pos: usize) -> Result<(String, String, Vec<u8>)> {
    let (mime, data) = text(&v["data_url"])
        .strip_prefix("data:")
        .and_then(|s| s.split_once(";base64,"))
        .ok_or_else(|| Error::bad("图片格式错误"))?;
    let mime = mime.to_lowercase();
    let bytes = STANDARD
        .decode(data)
        .map_err(|_| Error::bad("图片编码不正确"))?;
    if bytes.len() > 5 * 1024 * 1024 {
        return err(400, "单张图片不能超过 5 MB");
    }
    let ext = match mime.as_str() {
        "image/png" if bytes.starts_with(b"\x89PNG\r\n\x1a\n") => "png",
        "image/jpeg" if bytes.starts_with(b"\xff\xd8\xff") => "jpg",
        "image/webp" if bytes.starts_with(b"RIFF") && bytes.get(8..12) == Some(b"WEBP") => "webp",
        _ => return err(400, "图片内容与文件类型不一致"),
    };
    let stem = std::path::Path::new(text(&v["name"]))
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("");
    let name: String = stem
        .chars()
        .map(|ch| {
            if ch.is_ascii_alphanumeric() || "._-".contains(ch) {
                ch
            } else {
                '-'
            }
        })
        .take(80)
        .collect();
    let name = name.trim_matches(['.', '-']);
    Ok((
        if name.is_empty() {
            format!("moment-{}.{ext}", pos + 1)
        } else {
            format!("{name}.{ext}")
        },
        mime,
        bytes,
    ))
}
pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    if ctx.call.method == "GET" {
        return Ok(json!({"moments":list(ctx)?}));
    }
    let db = ctx.db;
    let org = ctx.org.id;
    let uid = ctx.a.uid()?;
    let b = &ctx.body;
    let stamp = now();
    let new = ctx.call.method == "POST";
    let mut old = if new {
        json!({"category":"milestone"})
    } else {
        one(
            db,
            "SELECT * FROM team_moments WHERE id=? AND org_unit_id=? AND deleted_at IS NULL",
            params![parts[1], org],
        )?
        .ok_or_else(|| Error(404, "团队时刻不存在".into()))?
    };
    let mut key = id(&old);
    if ctx.call.method == "DELETE" {
        db.execute(
            "UPDATE team_moments SET deleted_at=?,deleted_by=? WHERE id=?",
            params![stamp, uid, key],
        )?;
        db.execute("INSERT INTO recycle_bin(entity_type,entity_id,title,payload,deleted_by,deleted_at,status) VALUES('team_moment',?,?,'{}',?,?,'deleted')",
            params![key,text(&old["title"]),uid,stamp])?;
        ctx.audit().log(
            db,
            "team_moment.delete",
            "team_moment",
            key,
            "团队时刻已移入回收站",
            json!({}),
        )?;
        return Ok(json!({"message":"团队时刻已移入回收站","moments":list(ctx)?}));
    }
    for k in ["title", "story", "category", "event_date"] {
        if b.get(k).is_some() {
            old[k] = b[k].clone();
        }
    }
    let title = text(&old["title"]);
    let story = text(&old["story"]);
    let cat = text(&old["category"]);
    let day = text(&old["event_date"]);
    if title.is_empty() || title.chars().count() > 100 {
        return err(400, "标题为必填项，最多 100 个字符");
    }
    if story.is_empty() || story.chars().count() > 5000 {
        return err(400, "事迹为必填项，最多 5000 个字符");
    }
    if !matches!(cat, "milestone" | "delivery" | "honor" | "growth" | "team") {
        return err(400, "团队时刻分类不正确");
    }
    date(day)?;
    let empty = Vec::new();
    let values = |k| {
        b.get(k)
            .map(|v| v.as_array().ok_or_else(|| Error::bad("图片格式错误")))
            .transpose()
            .map(|v| v.unwrap_or(&empty))
    };
    let incoming = values(if new { "images" } else { "new_images" })?;
    if incoming.len() > 6 {
        return err(400, "每条团队时刻最多上传 6 张图片");
    }
    if new {
        db.execute("INSERT INTO team_moments(org_unit_id,title,story,category,event_date,created_by,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?)",params![org,title,story,cat,day,uid,stamp,stamp])?;
        key = db.last_insert_rowid();
    } else {
        let remove = values("remove_image_ids")?
            .iter()
            .map(|v| integer(v).ok_or_else(|| Error::bad("待删除图片标识不正确")))
            .collect::<Result<HashSet<_>>>()?;
        let deleted=db.execute("DELETE FROM team_moment_images WHERE moment_id=? AND id IN (SELECT value FROM json_each(?))",params![key,json!(remove)])?;
        if deleted != remove.len() {
            return err(400, "待删除图片不属于当前团队时刻");
        }
        db.execute("UPDATE team_moments SET title=?,story=?,category=?,event_date=?,updated_at=? WHERE id=?",params![title,story,cat,day,stamp,key])?;
    }
    if count(
        db,
        "SELECT count(*) FROM team_moment_images WHERE moment_id=?",
        [key],
    )? + incoming.len() as i64
        > 6
    {
        return err(400, "每条团队时刻最多保留 6 张图片");
    }
    let start = count(
        db,
        "SELECT coalesce(max(sort_order),-1)+1 FROM team_moment_images WHERE moment_id=?",
        [key],
    )?;
    for (i, image) in incoming.iter().enumerate() {
        let (name, mime, bytes) = decode(image, i)?;
        db.execute("INSERT INTO team_moment_images(moment_id,filename,mime_type,image_data,sort_order,created_at) VALUES(?,?,?,?,?,?)",
            params![key,name,mime,bytes,start+i as i64,stamp])?;
    }
    let (action, msg) = if new {
        ("team_moment.create", "团队时刻已发布")
    } else {
        ("team_moment.update", "团队时刻已更新")
    };
    ctx.audit().log(
        db,
        action,
        "team_moment",
        key,
        msg,
        json!({"title":title,"image_count":incoming.len()}),
    )?;
    Ok(json!({"message":msg,"moments":list(ctx)?}))
}
