//! Personal reminders and administrative recovery actions.
use crate::{api::Ctx, db::*, err, Error, Result};
use chrono::Days;
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::HashSet;

fn recycle(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    let uid = ctx.a.admin()?;
    let db = ctx.db;
    let mut result = json!({});
    if let Some(raw) = parts.get(1) {
        let key = raw
            .parse::<i64>()
            .map_err(|_| Error::bad("回收站编号无效"))?;
        let item = one(
            db,
            "SELECT * FROM recycle_bin WHERE id=? AND status='deleted'",
            [key],
        )?
        .ok_or_else(|| Error(404, "回收站记录不存在".into()))?;
        let entity = integer(&item["entity_id"]).ok_or_else(Error::internal)?;
        let kind = text(&item["entity_type"]);
        let purge = ctx.call.method == "DELETE";
        if kind == "user" {
            if purge {
                return err(400, "用户历史记录需要保留，只能停用或恢复账号");
            }
            crate::accounts::protect(ctx, &[entity])?;
            db.execute("UPDATE users SET active=1 WHERE id=?", [entity])?;
            crate::accounts::sync(db, entity)?;
        } else {
            let table = match kind {
                "team_post" => "team_posts",
                "team_reply" => "team_post_replies",
                "team_moment" => "team_moments",
                "meeting_item" => "meeting_items",
                "link" => "links",
                _ => return err(400, "该类型暂不支持此操作"),
            };
            let mut ids = vec![entity];
            if kind == "team_reply" {
                let payload = parse(&item["payload"]);
                if let Some(list) = payload["reply_ids"].as_array() {
                    ids.extend(list.iter().filter_map(integer));
                }
                if purge {
                    db.execute("DELETE FROM team_reply_reactions WHERE reply_id IN (SELECT id FROM team_post_replies
                        WHERE deleted_at IS NOT NULL AND id IN (SELECT value FROM json_each(?)))",[json!(ids)])?;
                }
            }
            let action = if purge {
                format!("DELETE FROM {table}")
            } else {
                format!("UPDATE {table} SET deleted_at=NULL,deleted_by=NULL")
            };
            db.execute(&format!("{action} WHERE deleted_at IS NOT NULL AND id IN (SELECT value FROM json_each(?))"),[json!(ids)])?;
        }
        let (status, action, msg) = if purge {
            ("purged", "recycle.purge", "内容已彻底删除")
        } else {
            ("restored", "recycle.restore", "内容已恢复")
        };
        db.execute(
            "UPDATE recycle_bin SET status=?,resolved_by=?,resolved_at=? WHERE id=?",
            params![status, uid, now(), key],
        )?;
        ctx.audit()
            .log(db, action, kind, entity, msg, json!({"recycle_id":key}))?;
        result["message"] = json!(msg);
    }
    let mut items=rows(db,"SELECT r.*,u.display_name AS deleted_by_name FROM recycle_bin r LEFT JOIN users u ON u.id=r.deleted_by
        WHERE r.status='deleted' ORDER BY r.deleted_at DESC,r.id DESC",[])?;
    for item in &mut items {
        let label = match text(&item["entity_type"]) {
            "user" => "用户",
            "team_post" => "讨论主题",
            "team_reply" => "团队回复",
            "team_moment" => "团队时刻",
            "link" => "常用链接",
            "meeting_item" => "会议议题",
            other => other,
        };
        item["entity_label"] = json!(label);
        item["can_purge"] = json!(item["entity_type"] != "user");
        let payload = parse(&item["payload"]);
        item["payload"] = if payload.is_object() {
            payload
        } else {
            json!({})
        };
    }
    result["items"] = Value::Array(items);
    Ok(result)
}
fn reminders(ctx: &Ctx) -> Result<Value> {
    let uid = ctx.a.uid()?;
    let db = ctx.db;
    let stamp = today();
    let day = stamp.to_string();
    let end = (stamp + Days::new(3)).to_string();
    let args = params![uid, day, end];
    let mut items = vec![];
    if ctx.a.require(db, "morning", "GET").is_ok() {
        items.extend(rows(db,"SELECT 'morning:'||id||':'||coalesce(updated_at,'') AS key,'morning' AS type,
            CASE WHEN status='risk' OR nullif(due_date,'')<?2 THEN 'danger' ELSE 'warning' END AS level,title,
            coalesce(nullif(blocker,''),'截止 '||nullif(due_date,''),'高优先级事项待推进') AS detail,
            coalesce(nullif(due_date,''),item_date) AS date,'morning' AS page FROM morning_items
            WHERE owner_id=?1 AND active=1 AND status!='done' AND item_date=?2 AND (status='risk' OR priority='high' OR due_date<=?3)",args)?);
    }
    if ctx.a.require(db, "meetings", "GET").is_ok() {
        items.extend(rows(db,"SELECT 'meeting-item:'||i.id||':'||coalesce(i.due_date,'')||':'||i.status AS key,'meeting' AS type,
            CASE WHEN nullif(i.due_date,'')<?2 THEN 'danger' ELSE 'info' END AS level,i.title,
            m.title||' · '||CASE WHEN nullif(i.due_date,'')<?2 THEN '已逾期' ELSE '行动项待处理' END AS detail,
            coalesce(nullif(i.due_date,''),m.meeting_date) AS date,'meetings' AS page FROM meeting_items i JOIN meetings m ON i.meeting_id=m.id
            WHERE i.owner_id=?1 AND i.deleted_at IS NULL AND i.status!='done' AND (i.due_date<=?3 OR m.meeting_date BETWEEN ?2 AND ?3)",args)?);
    }
    if ctx.a.require(db, "shifts", "GET").is_ok() {
        items.extend(rows(db,"SELECT 'shift:'||s.id||':'||s.shift_date||':'||s.shift_type AS key,'shift' AS type,'info' AS level,
            m.name||' · '||CASE WHEN s.shift_type='day' THEN '白班' ELSE '夜班' END AS title,'近期排班，请提前确认交接安排' AS detail,
            s.shift_date AS date,'shifts' AS page FROM shifts s JOIN machines m ON m.id=s.machine_id WHERE s.user_id=?1 AND s.shift_date BETWEEN ?2 AND ?3",args)?);
    }
    if ctx.call.method == "PATCH" {
        let keys = &ctx.body["keys"];
        let list = if ctx.body["all"] == true || ctx.body["all"] == 1 {
            items.iter().map(|v| text(&v["key"])).collect::<Vec<_>>()
        } else {
            match keys {
                Value::Array(list) => list.iter().map(text).collect(),
                Value::String(s) => vec![s.as_str()],
                Value::Null => vec![],
                _ => return err(400, "提醒标识格式不正确"),
            }
        };
        let time = now();
        for k in list.into_iter().filter(|s| !s.is_empty()) {
            db.execute("INSERT INTO reminder_reads(user_id,reminder_key,read_at) VALUES(?,?,?) ON CONFLICT(user_id,reminder_key)
               DO UPDATE SET read_at=excluded.read_at",params![uid,k.chars().take(240).collect::<String>(),time])?;
        }
    }
    let read: HashSet<String> = db
        .prepare("SELECT reminder_key FROM reminder_reads WHERE user_id=?")?
        .query_map([uid], |r| r.get(0))?
        .collect::<rusqlite::Result<_>>()?;
    let priority = |v: &Value| match text(&v["level"]) {
        "danger" => 0,
        "warning" => 1,
        _ => 2,
    };
    items.sort_by(|a, b| {
        (priority(a), text(&a["date"]), text(&a["title"])).cmp(&(
            priority(b),
            text(&b["date"]),
            text(&b["title"]),
        ))
    });
    let mut unread = 0;
    for item in &mut items {
        item["read"] = json!(read.contains(text(&item["key"])));
        if item["read"] != true {
            unread += 1;
        }
    }
    Ok(json!({"items":items,"unread":unread}))
}
pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    if parts[0] == "reminders" {
        reminders(ctx)
    } else {
        recycle(ctx, parts)
    }
}
