use crate::{api::Ctx, db::*, err, org::id, Error, Result};
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
const VISIBLE: &str =
    "FROM team_posts p JOIN users u ON u.id=p.user_id LEFT JOIN org_units o ON o.id=p.org_unit_id
    WHERE p.deleted_at IS NULL AND (p.org_unit_id IN (SELECT value FROM json_each(?1)) OR
    (p.category='announcement' AND p.org_unit_id IN (SELECT value FROM json_each(?2))))";
const REPLIES: &str =
    "(SELECT count(*) FROM team_post_replies r WHERE r.post_id=p.id AND r.deleted_at IS NULL)";
fn category(k: &str) -> Result<()> {
    if !matches!(
        k,
        "general" | "field" | "retrospective" | "roast" | "announcement"
    ) {
        return err(400, "讨论分类不正确");
    }
    Ok(())
}
fn flags(ctx: &Ctx, p: &mut Value) {
    p["inherited"] = json!(!ctx
        .org
        .visible
        .contains(&integer(&p["org_unit_id"]).unwrap_or(0)));
    p["mine"] = json!(p["user_id"] == ctx.a.user["id"]);
}
fn page(ctx: &Ctx) -> Result<Value> {
    let db = ctx.db;
    let c = ctx.call;
    let number = |name, default| {
        c.query.get(name).map_or(Ok(default), |s| {
            s.parse::<i64>().map_err(|_| Error::bad("分页参数不正确"))
        })
    };
    let size = number("page_size", 12)?.clamp(1, 50);
    let cat = c.q("category");
    if !matches!(cat, "all" | "") {
        category(cat)?;
    }
    let keyword = c.q("keyword").trim();
    if keyword.chars().count() > 80 {
        return err(400, "搜索关键词最多 80 字");
    }
    let order = match c.q("sort") {
        "popular" => REPLIES,
        "views" => "p.view_count",
        _ => "coalesce(p.updated_at,p.created_at)",
    };
    let scope = json!(ctx.org.visible);
    let inherited = json!(ctx.org.ancestors);
    let uid = if c.q("mine") == "1" {
        ctx.a.uid().unwrap_or(-1)
    } else {
        0
    };
    let pattern = format!("%{keyword}%");
    // Rank narrow rows first. Only fetch bodies and author details for the page and top three.
    let base = "FROM team_posts p WHERE p.deleted_at IS NULL AND (
        p.org_unit_id IN (SELECT value FROM json_each(?1)) OR
        (p.category='announcement' AND p.org_unit_id IN (SELECT value FROM json_each(?2))))";
    let mut filtered =
        format!("{base} AND (?3 IN ('','all') OR p.category=?3) AND (?4=0 OR p.user_id=?4)");
    if !keyword.is_empty() {
        filtered.push_str(
            " AND (p.title LIKE ?5 OR p.content LIKE ?5 OR p.user_id IN (
            SELECT id FROM users WHERE display_name LIKE ?5 OR username LIKE ?5))",
        );
    } else {
        filtered.push_str(" AND ?5='%%'");
    }
    let total = count(
        db,
        &format!("SELECT count(*) {filtered}"),
        params![scope, inherited, cat, uid, pattern],
    )?;
    let page = number("page", 1)?.clamp(1, ((total + size - 1) / size).max(1));
    let mut posts=rows(db,&format!("WITH page AS MATERIALIZED (
        SELECT p.id, p.pinned, {order} AS rank {filtered} ORDER BY p.pinned DESC,rank DESC,p.id DESC LIMIT ?6 OFFSET ?7)
        SELECT p.id,p.user_id,p.org_unit_id,p.title,p.category,p.status,p.pinned,p.view_count,p.created_at,
        p.updated_at,substr(p.content,1,160) AS content,u.display_name,u.username,o.name AS org_unit_name,
        {REPLIES} AS reply_count,last.created_at AS last_reply_at,ru.display_name AS last_reply_name
        FROM page JOIN team_posts p ON p.id=page.id JOIN users u ON u.id=p.user_id LEFT JOIN org_units o ON o.id=p.org_unit_id
        LEFT JOIN team_post_replies last ON last.id=(SELECT id FROM team_post_replies r WHERE r.post_id=p.id AND r.deleted_at IS NULL ORDER BY created_at DESC,id DESC LIMIT 1)
        LEFT JOIN users ru ON ru.id=last.user_id ORDER BY page.pinned DESC,page.rank DESC,page.id DESC"),params![scope,inherited,cat,uid,pattern,size,(page-1)*size])?;
    for p in &mut posts {
        flags(ctx, p);
    }
    let hot = rows(
        db,
        &format!(
            "WITH hot AS MATERIALIZED (
        SELECT p.id,{REPLIES}*3+p.view_count AS rank {base} ORDER BY rank DESC,p.id DESC LIMIT 3)
        SELECT p.id,p.title,substr(p.content,1,80) AS content,p.view_count,{REPLIES} AS reply_count
        FROM hot JOIN team_posts p ON p.id=hot.id ORDER BY hot.rank DESC,p.id DESC"
        ),
        params![scope, inherited],
    )?;
    let active=rows(db,&format!("SELECT u.display_name,a.topics FROM (
        SELECT p.user_id,count(*) AS topics {base} GROUP BY p.user_id ORDER BY topics DESC,p.user_id LIMIT 6) a
        JOIN users u ON u.id=a.user_id ORDER BY a.topics DESC,u.id"),params![scope,inherited])?;
    Ok(
        json!({"posts":posts,"hot":hot,"active":active,"pagination":{"page":page,"page_size":size,"total":total}}),
    )
}
fn reactions(ctx: &Ctx, kind: &str, ids: Value) -> Result<HashMap<i64, Vec<Value>>> {
    let mut groups = HashMap::new();
    let vals=rows(ctx.db,&format!("SELECT {kind}_id AS fk,reaction,count(*) AS count,max(user_id=?1) AS mine
        FROM team_{kind}_reactions WHERE {kind}_id IN (SELECT value FROM json_each(?2)) GROUP BY fk,reaction
        ORDER BY coalesce(nullif(instr('|+1|👍|👏|😊|🎉|收到|辛苦了|已跟进|','|'||reaction||'|'),0),1000),count DESC,reaction"),
        params![ctx.a.uid().unwrap_or(-1),ids])?;
    for v in vals {
        groups
            .entry(integer(&v["fk"]).unwrap_or_default())
            .or_insert_with(Vec::new)
            .push(json!({"reaction":v["reaction"],"mine":v["mine"]==1,"count":v["count"]}));
    }
    Ok(groups)
}
fn list(ctx: &Ctx, key: Option<i64>) -> Result<Value> {
    if key.is_none() && ctx.call.method != "GET" && ctx.call.header("x-team-compact") == "1" {
        return Ok(Value::Null);
    }
    let mut posts=rows(ctx.db,&format!("SELECT p.*,u.display_name,u.username,o.name AS org_unit_name {VISIBLE}
        AND (?3 IS NULL OR p.id=?3) ORDER BY p.pinned DESC,coalesce(p.updated_at,p.created_at) DESC,p.id DESC"),
        params![json!(ctx.org.visible),json!(ctx.org.ancestors),key])?;
    let ids = json!(posts.iter().map(id).collect::<Vec<_>>());
    let replies=rows(ctx.db,"SELECT r.*,u.display_name FROM team_post_replies r JOIN users u ON u.id=r.user_id
        WHERE r.post_id IN (SELECT value FROM json_each(?)) AND r.deleted_at IS NULL ORDER BY r.created_at,r.id",[&ids])?;
    let mut post_reacts = reactions(ctx, "post", ids)?;
    let mut reply_reacts = reactions(
        ctx,
        "reply",
        json!(replies.iter().map(id).collect::<Vec<_>>()),
    )?;
    let mut nested: HashMap<(i64, i64), Vec<Value>> = HashMap::new();
    let mut totals: HashMap<i64, (usize, Value, Value)> = HashMap::new();
    let keys: HashSet<_> = replies.iter().map(id).collect();
    for mut r in replies.into_iter().rev() {
        let post = integer(&r["post_id"]).unwrap_or_default();
        let rid = id(&r);
        let parent = integer(&r["parent_reply_id"])
            .filter(|i| keys.contains(i))
            .unwrap_or_default();
        let last = totals
            .entry(post)
            .or_insert_with(|| (0, r["created_at"].clone(), r["display_name"].clone()));
        last.0 += 1;
        r["mine"] = json!(r["user_id"] == ctx.a.user["id"]);
        r["reactions"] = Value::Array(reply_reacts.remove(&rid).unwrap_or_default());
        let mut children = nested.remove(&(post, rid)).unwrap_or_default();
        children.reverse();
        r["replies"] = Value::Array(children);
        nested.entry((post, parent)).or_default().push(r);
    }
    for p in &mut posts {
        flags(ctx, p);
        let key = id(p);
        let (total, stamp, name) = totals.remove(&key).unwrap_or_default();
        let mut roots = nested.remove(&(key, 0)).unwrap_or_default();
        roots.reverse();
        p["replies"] = Value::Array(roots);
        p["reply_count"] = json!(total);
        p["last_reply_at"] = stamp;
        p["last_reply_name"] = name;
        p["reactions"] = Value::Array(post_reacts.remove(&key).unwrap_or_default());
    }
    Ok(Value::Array(posts))
}
fn visible(ctx: &Ctx, key: i64) -> Result<Value> {
    one(
        ctx.db,
        &format!("SELECT p.* {VISIBLE} AND p.id=?3"),
        params![json!(ctx.org.visible), json!(ctx.org.ancestors), key],
    )?
    .ok_or_else(|| Error(404, "讨论主题不存在或无权访问".into()))
}
pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    let db = ctx.db;
    let b = &ctx.body;
    let key = parts
        .get(1)
        .map(|s| s.parse::<i64>().map_err(|_| Error::bad("编号无效")))
        .transpose()?
        .unwrap_or(0);
    if ctx.call.method == "GET" {
        if parts.len() == 1 {
            if ctx.call.q("paged") == "1" {
                return page(ctx);
            }
            return Ok(json!({"posts":list(ctx,None)?}));
        }
        visible(ctx, key)?;
        if ctx.call.q("view") != "refresh" {
            db.execute(
                "UPDATE team_posts SET view_count=view_count+1 WHERE id=?",
                [key],
            )?;
        }
        let mut posts = list(ctx, Some(key))?;
        return Ok(json!({"post":posts[0].take()}));
    }
    let uid = ctx.a.uid()?;
    let admin = ctx.a.admin().is_ok();
    let stamp = now();
    let msg = match (ctx.call.method.as_str(), parts) {
        ("POST", ["team-posts"]) | ("PATCH", ["team-posts", _]) => {
            let creating = parts.len() == 1;
            let mut old = if creating {
                json!({"category":"general","status":"open","pinned":0})
            } else {
                let p = visible(ctx, key)?;
                if !ctx
                    .org
                    .visible
                    .contains(&integer(&p["org_unit_id"]).unwrap_or_default())
                {
                    return err(404, "记录不存在或无权访问");
                }
                if !admin && p["user_id"] != uid {
                    return err(403, "只能修改自己发布的主题");
                }
                p
            };
            let mut touched = Vec::new();
            for k in ["title", "content", "category", "status", "pinned"] {
                if creating && matches!(k, "status" | "pinned") {
                    continue;
                }
                if let Some(v) = b.get(k) {
                    old[k] = v.clone();
                    touched.push(k);
                }
            }
            if touched.is_empty() {
                return err(400, "没有可更新字段");
            }
            let content = text(&old["content"]);
            let mut title = text(&old["title"]).to_owned();
            if creating && title.is_empty() {
                title = content.chars().take(40).collect();
            }
            if !(1..=80).contains(&title.chars().count())
                || !(1..=2000).contains(&content.chars().count())
            {
                return err(400, "标题应为 1 至 80 字，内容应为 1 至 2000 字");
            }
            let cat = text(&old["category"]);
            category(cat)?;
            if !admin && (cat == "announcement" || touched.contains(&"pinned")) {
                return err(403, "仅管理员可发布公告或置顶");
            }
            let kind = if cat == "roast" { "roast" } else { "comment" };
            if creating {
                db.execute("INSERT INTO team_posts(user_id,kind,title,category,status,pinned,view_count,content,org_unit_id,updated_at,created_at)
                    VALUES(?,?,?,?,'open',0,0,?,?,?,?)",params![uid,kind,title,cat,content,ctx.org.id,stamp,stamp])?;
                ctx.audit().log(
                    db,
                    "team_post.create",
                    "team_post",
                    db.last_insert_rowid(),
                    "团队讨论主题已发布",
                    json!({"title":title,"category":cat}),
                )?;
                "已发布"
            } else {
                let status = text(&old["status"]);
                if !matches!(status, "open" | "resolved") {
                    return err(400, "讨论状态不正确");
                }
                db.execute("UPDATE team_posts SET kind=?,title=?,category=?,content=?,status=?,pinned=?,updated_at=? WHERE id=?",
                    params![kind,title,cat,content,status,old["pinned"]==1||old["pinned"]==true,stamp,key])?;
                ctx.audit().log(
                    db,
                    "team_post.update",
                    "team_post",
                    key,
                    "团队讨论主题已更新",
                    json!({"fields":touched}),
                )?;
                "主题已更新"
            }
        }
        ("POST", ["team-posts", _, "replies"]) => {
            visible(ctx, key)?;
            let content = text(&b["content"]);
            if !(1..=200).contains(&content.chars().count()) {
                return err(400, "回复应为 1 到 200 字");
            }
            let parent = integer(&b["parent_reply_id"]).filter(|v| *v != 0);
            if let Some(pid) = parent {
                if count(db,"SELECT count(*) FROM team_post_replies WHERE id=? AND post_id=? AND deleted_at IS NULL",[pid,key])?==0{return err(404,"被回复的内容不存在")}
            }
            db.execute("INSERT INTO team_post_replies(post_id,parent_reply_id,user_id,content,created_at) VALUES(?,?,?,?,?)",params![key,parent,uid,content,stamp])?;
            db.execute(
                "UPDATE team_posts SET updated_at=? WHERE id=?",
                params![stamp, key],
            )?;
            ctx.audit().log(
                db,
                "team_reply.create",
                "team_post",
                key,
                "团队讨论新增回复",
                json!({"parent_reply_id":parent}),
            )?;
            "已回复"
        }
        ("POST", [source, _, "reactions"]) => {
            let kind = if *source == "team-posts" {
                visible(ctx, key)?;
                "post"
            } else {
                let reply = one(
                    db,
                    "SELECT post_id FROM team_post_replies WHERE id=? AND deleted_at IS NULL",
                    [key],
                )?
                .ok_or_else(|| Error(404, "回复不存在".into()))?;
                visible(ctx, integer(&reply["post_id"]).unwrap_or_default())?;
                "reply"
            };
            let reaction = b["reaction"].as_str().unwrap_or("+1").trim();
            if !(1..=24).contains(&reaction.chars().count())
                || reaction.chars().any(char::is_control)
            {
                return err(400, "回应内容不支持");
            }
            if db.execute(&format!("DELETE FROM team_{kind}_reactions WHERE {kind}_id=? AND user_id=? AND reaction=?"),params![key,uid,reaction])?==0{
                db.execute(&format!("INSERT INTO team_{kind}_reactions({kind}_id,user_id,reaction,created_at) VALUES(?,?,?,?)"),params![key,uid,reaction,stamp])?;
            }
            "已更新回应"
        }
        ("DELETE", ["team-posts", _]) => {
            let post = visible(ctx, key)?;
            if !ctx
                .org
                .visible
                .contains(&integer(&post["org_unit_id"]).unwrap_or_default())
            {
                return err(404, "记录不存在或无权访问");
            }
            if !admin && post["user_id"] != uid {
                return err(403, "只能删除自己发布的主题");
            }
            db.execute(
                "UPDATE team_posts SET deleted_by=?,deleted_at=? WHERE id=?",
                params![uid, stamp, key],
            )?;
            db.execute("INSERT INTO recycle_bin(entity_type,entity_id,title,payload,deleted_by,deleted_at,status) VALUES('team_post',?,?,'{}',?,?,'deleted')",
                params![key,text(&post["title"]),uid,stamp])?;
            ctx.audit().log(
                db,
                "team_post.delete",
                "team_post",
                key,
                "团队讨论主题已删除",
                json!({}),
            )?;
            "讨论主题已移入回收站"
        }
        ("DELETE", ["team-replies", _]) => {
            let r = one(
                db,
                "SELECT * FROM team_post_replies WHERE id=? AND deleted_at IS NULL",
                [key],
            )?
            .ok_or_else(|| Error(404, "回复不存在".into()))?;
            let pid = integer(&r["post_id"]).unwrap_or_default();
            visible(ctx, pid)?;
            if !admin && r["user_id"] != uid {
                return err(403, "只能删除自己的回复");
            }
            let ids=rows(db,"WITH RECURSIVE children(id) AS (SELECT ? UNION SELECT r.id FROM team_post_replies r
                JOIN children c ON r.parent_reply_id=c.id WHERE post_id=? AND deleted_at IS NULL) SELECT id FROM children",[key,pid])?;
            let ids = json!(ids.iter().map(id).collect::<Vec<_>>());
            db.execute("UPDATE team_post_replies SET deleted_at=?,deleted_by=? WHERE id IN (SELECT value FROM json_each(?))",params![stamp,uid,ids])?;
            db.execute("INSERT INTO recycle_bin(entity_type,entity_id,title,payload,deleted_by,deleted_at,status) VALUES('team_reply',?,?,?,?,?,'deleted')",
                params![key,text(&r["content"]).chars().take(60).collect::<String>(),json!({"reply_ids":ids}),uid,stamp])?;
            ctx.audit().log(
                db,
                "team_reply.delete",
                "team_post_reply",
                key,
                "团队对话回复已删除",
                json!({"deleted_count":ids.as_array().unwrap().len()}),
            )?;
            "回复已移入回收站"
        }
        _ => return err(404, "接口不存在"),
    };
    Ok(json!({"message":msg,"posts":list(ctx,None)?}))
}
