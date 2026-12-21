//! Team-scoped meeting and attendance transactions.
mod agenda;
mod library;
use crate::{api::Ctx, db::*, err, org::id, Error, Result};
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};

fn group(rows: Vec<Value>, key: &str) -> HashMap<i64, Vec<Value>> {
    let mut result = HashMap::new();
    for row in rows {
        result
            .entry(row[key].as_i64().unwrap_or_default())
            .or_insert_with(Vec::new)
            .push(row);
    }
    result
}

fn list(ctx: &Ctx) -> Result<Vec<Value>> {
    let c = ctx.call;
    let db = ctx.db;
    let region = json!(ctx
        .org
        .visible
        .iter()
        .chain(ctx.org.ancestors.iter())
        .collect::<Vec<_>>());
    let mut meetings = rows(
        db,
        "SELECT m.*,u.display_name AS creator,o.name AS org_unit_name FROM meetings m
        JOIN users u ON u.id=m.created_by LEFT JOIN org_units o ON o.id=m.org_unit_id
        WHERE (?1='' OR m.meeting_date>=?1) AND (?2='' OR m.meeting_date<=?2)
        AND m.org_unit_id IN (SELECT value FROM json_each(?3)) ORDER BY m.meeting_date DESC",
        params![c.q("from"), c.q("to"), region],
    )?;
    let ids = json!(meetings.iter().map(id).collect::<Vec<_>>());
    let mut items=group(rows(db,"SELECT i.*,u.display_name AS owner_name,c.display_name AS created_by_name,
        t.name AS type_name,t.color AS type_color,o.title AS option_title
        FROM meeting_items i LEFT JOIN users u ON u.id=i.owner_id LEFT JOIN users c ON c.id=i.created_by
        LEFT JOIN meeting_topic_types t ON t.id=i.type_id LEFT JOIN meeting_topic_options o ON o.id=i.option_id
        WHERE i.deleted_at IS NULL AND i.meeting_id IN (SELECT value FROM json_each(?))
        ORDER BY i.meeting_id,i.sort_order,i.created_at",[&ids])?,"meeting_id");
    let mut attendance=group(rows(db,"SELECT a.*,u.display_name FROM meeting_attendance a JOIN users u ON u.id=a.user_id
        WHERE u.org_unit_id=? AND a.meeting_id IN (SELECT value FROM json_each(?)) ORDER BY u.display_name",params![ctx.org.id,ids])?,"meeting_id");
    let mut topics=group(rows(db,"SELECT l.meeting_id,t.id,t.name,t.color,t.sort_order FROM meeting_topic_links l
        JOIN meeting_topic_types t ON t.id=l.type_id WHERE t.active=1 AND l.meeting_id IN (SELECT value FROM json_each(?))
        ORDER BY l.sort_order,t.sort_order,t.id",[&ids])?,"meeting_id");
    for m in &mut meetings {
        let key = id(m);
        let agenda = items.remove(&key).unwrap_or_default();
        let mut votes = attendance.remove(&key).unwrap_or_default();
        let mut tags = topics.remove(&key).unwrap_or_default();
        for t in &mut tags {
            t.as_object_mut().unwrap().remove("meeting_id");
        }
        for item in &agenda {
            if let Some(t) = integer(&item["type_id"]) {
                if !tags.iter().any(|v| id(v) == t) {
                    tags.push(json!({"id":t,"name":item["type_name"].as_str().or(item["section"].as_str()).unwrap_or("议题"),
                        "color":item["type_color"].as_str().unwrap_or("#3370ff"),"sort_order":999}));
                }
            }
        }
        m["inherited"] = json!(!ctx
            .org
            .visible
            .contains(&integer(&m["org_unit_id"]).unwrap_or_default()));
        if !m["participant_user_ids"].is_null() {
            let invited = parse(&m["participant_user_ids"]);
            let valid = invited
                .as_array()
                .ok_or_else(|| Error(409, "参会名单无效，请核对会议记录".into()))?;
            votes.retain(|r| valid.contains(&r["user_id"]));
            m["participant_user_ids"] = invited;
        }
        m["items"] = Value::Array(agenda);
        m["attendance"] = Value::Array(votes);
        m["topic_type_ids"] = json!(tags.iter().map(id).collect::<Vec<_>>());
        m["topic_types"] = Value::Array(tags);
    }
    Ok(meetings)
}
fn topic(ctx: &Ctx, mid: i64, topic: i64, uid: i64) -> Result<()> {
    ctx.db.execute("INSERT OR IGNORE INTO meeting_topic_links(meeting_id,type_id,sort_order,created_by,created_at)
      SELECT m.id,t.id,t.sort_order,?,? FROM meetings m JOIN meeting_topic_types t ON m.org_unit_id=t.org_unit_id
      WHERE m.id=? AND t.id=? AND t.active=1",params![uid,now(),mid,topic])?;
    Ok(())
}
fn participants(ctx: &Ctx) -> Result<Option<Vec<i64>>> {
    let Some(v) = ctx.body.get("participant_user_ids") else {
        return Ok(None);
    };
    let msg = "请至少选择一位有效参会人";
    let input = v
        .as_array()
        .filter(|a| !a.is_empty())
        .ok_or_else(|| Error::bad(msg))?;
    let mut ids = Vec::new();
    let mut seen = HashSet::new();
    for v in input {
        let n = v
            .as_i64()
            .filter(|n| *n > 0)
            .ok_or_else(|| Error::bad(msg))?;
        if seen.insert(n) {
            ids.push(n)
        }
    }
    if count(ctx.db,"SELECT count(*) FROM users WHERE active=1 AND org_unit_id=? AND id IN (SELECT value FROM json_each(?))",params![ctx.org.id,json!(ids)])?!=ids.len() as i64{
        return err(400,"参会人必须是当前团队的有效账号")
    }
    Ok(Some(ids))
}
fn save(ctx: &Ctx, mid: Option<i64>) -> Result<Value> {
    let b = &ctx.body;
    let db = ctx.db;
    let uid = ctx.a.uid()?;
    let start = text(&b["start_time"]);
    if !time_valid(start) {
        return err(400, "会议开始时间格式不正确");
    }
    let start = (!start.is_empty()).then_some(start);
    if let Some(mid) = mid {
        ctx.a.admin()?;
        let previous = meeting(ctx, mid)?;
        if b.get("participant_user_ids").is_some() && locked(&previous) {
            return err(409, "请先重新开启会议再更新参会人");
        }
        let invited = participants(ctx)?;
        let fields = [
            "meeting_date",
            "start_time",
            "title",
            "summary",
            "status",
            "participant_user_ids",
        ];
        let changed = fields
            .into_iter()
            .filter(|k| b.get(k).is_some())
            .collect::<Vec<_>>();
        if changed.is_empty() {
            return err(400, "没有可更新字段");
        }
        for k in &changed {
            if matches!(*k, "title" | "meeting_date") && text(&b[k]).is_empty() {
                return err(400, "会议日期和标题不能为空");
            }
            if *k == "status"
                && !matches!(
                    text(&b[k]),
                    "draft" | "scheduled" | "in_progress" | "completed" | "archived"
                )
            {
                return err(400, "会议状态不正确");
            }
            let value = match *k {
                "start_time" => start.map(str::to_owned),
                "participant_user_ids" => Some(json!(invited).to_string()),
                _ => Some(text(&b[k]).to_owned()),
            };
            db.execute(
                &format!("UPDATE meetings SET {k}=? WHERE id=?"),
                params![value, mid],
            )?;
        }
        ctx.audit().log(
            db,
            "meeting.update",
            "meeting",
            mid,
            "会议状态或信息已更新",
            json!({"fields":changed}),
        )?;
        return Ok(json!({"message":"会议已更新","meetings":list(ctx)?}));
    }
    let invited = participants(ctx)?;
    let default = setting(db, "meeting_default_title", "周例会")?;
    let day = if text(&b["meeting_date"]).is_empty() {
        today().to_string()
    } else {
        date(text(&b["meeting_date"]))?.to_string()
    };
    let title = if text(&b["title"]).is_empty() {
        &default
    } else {
        text(&b["title"])
    };
    db.execute("INSERT INTO meetings(meeting_date,start_time,title,summary,status,created_by,org_unit_id,created_at,participant_user_ids)
        VALUES(?,?,?,?,'draft',?,?,?,?)",params![day,start,title,text(&b["summary"]),uid,ctx.org.id,now(),invited.as_ref().map(|list|json!(list))])?;
    let mid = db.last_insert_rowid();
    for v in b["topic_type_ids"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(integer)
    {
        topic(ctx, mid, v, uid)?;
    }
    ctx.audit().log(
        db,
        "meeting.create",
        "meeting",
        mid,
        "会议已创建",
        json!({"meeting_date":day,"participant_user_ids":invited}),
    )?;
    Ok(json!({"message":"会议已创建","meeting_id":mid,"meetings":list(ctx)?}))
}
fn meeting(ctx: &Ctx, mid: i64) -> Result<Value> {
    one(
        ctx.db,
        "SELECT * FROM meetings WHERE id=? AND org_unit_id=?",
        [mid, ctx.org.id],
    )?
    .ok_or_else(|| Error(404, "当前团队下未找到该会议".into()))
}
fn locked(m: &Value) -> bool {
    matches!(text(&m["status"]), "completed" | "archived")
}

fn attendance(ctx: &Ctx, mid: i64) -> Result<Value> {
    let uid = ctx.a.uid()?;
    if ctx.a.user["user_type"] == "guest" {
        return err(403, "访客不能签到");
    }
    let b = &ctx.body;
    let db = ctx.db;
    let status = b["status"]
        .as_str()
        .filter(|s| !s.is_empty())
        .unwrap_or("present");
    if !matches!(status, "present" | "leave" | "late" | "absent") {
        return err(400, "参会状态不正确");
    }
    let meeting = meeting(ctx, mid)?;
    let member = integer(&b["user_id"]).unwrap_or(0);
    if count(
        db,
        "SELECT count(*) FROM users WHERE id=? AND active=1 AND org_unit_id=?",
        [member, ctx.org.id],
    )? != 1
    {
        return err(400, "签到成员不属于当前团队");
    }
    if locked(&meeting) {
        return err(409, "已结束会议不能签到");
    }
    if !meeting["participant_user_ids"].is_null()
        && !parse(&meeting["participant_user_ids"])
            .as_array()
            .is_some_and(|ids| ids.contains(&json!(member)))
    {
        return err(400, "该成员不在本场会议参会名单中");
    }
    let mut required = matches!(status, "late" | "absent");
    let (amount, done, note) = if ctx.a.admin().is_ok() {
        let amount = if !required || b["donation_amount"].is_null() || b["donation_amount"] == "" {
            0.
        } else {
            b["donation_amount"]
                .as_f64()
                .or_else(|| text(&b["donation_amount"]).parse().ok())
                .filter(|n| n.is_finite())
                .ok_or_else(|| Error::bad("乐捐金额不正确"))?
                .max(0.)
        };
        (
            amount,
            required && (b["donation_done"] == true || b["donation_done"] == 1),
            text(&b["note"]).to_owned(),
        )
    } else {
        if b.get("donation_amount").is_some() || b.get("donation_done").is_some() {
            return err(403, "乐捐金额和收款状态仅管理员可修改");
        }
        let prev=one(db,"SELECT donation_amount,donation_done,note FROM meeting_attendance WHERE meeting_id=? AND user_id=?",[mid,member])?.unwrap_or_default();
        let money = prev["donation_amount"].as_f64().unwrap_or(0.);
        let done = prev["donation_done"] == 1;
        required |= money != 0. || done;
        (money, done, prev["note"].as_str().unwrap_or("").to_owned())
    };
    db.execute("INSERT INTO meeting_attendance(meeting_id,user_id,status,donation_required,donation_amount,donation_done,note,updated_by,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(meeting_id,user_id) DO UPDATE SET status=excluded.status,
        donation_required=excluded.donation_required, donation_amount=excluded.donation_amount, donation_done=excluded.donation_done,
        note=excluded.note,updated_by=excluded.updated_by,updated_at=excluded.updated_at",params![mid,member,status,required,amount,done,note,uid,now()])?;
    ctx.audit().log(
        db,
        "attendance.upsert",
        "meeting_attendance",
        mid,
        "参会状态已更新",
        json!({"meeting_id":mid,"user_id":member,"status":status,"donation_amount":amount}),
    )?;
    Ok(json!({"message":"参会状态已更新","meetings":list(ctx)?}))
}
fn topics(ctx: &Ctx) -> Result<Value> {
    let mut types = rows(
        ctx.db,
        "SELECT * FROM meeting_topic_types WHERE active=1 AND org_unit_id=? ORDER BY sort_order,id",
        [ctx.org.id],
    )?;
    let mut options = group(
        rows(
            ctx.db,
            "SELECT o.*,u.display_name AS owner_name FROM meeting_topic_options o
        JOIN meeting_topic_types t ON t.id=o.type_id LEFT JOIN users u ON u.id=o.owner_id
        WHERE o.active=1 AND t.active=1 AND t.org_unit_id=? ORDER BY o.sort_order,o.id",
            [ctx.org.id],
        )?,
        "type_id",
    );
    for t in &mut types {
        t["options"] = Value::Array(options.remove(&id(t)).unwrap_or_default())
    }
    Ok(json!({"types":types}))
}
pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    let mid = || {
        parts[1]
            .parse::<i64>()
            .map_err(|_| Error::bad("会议编号无效"))
    };
    match (ctx.call.method.as_str(), parts) {
        ("GET", ["meetings"]) => Ok(
            json!({"meetings":list(ctx)?,"attendance_users":ctx.org.users(ctx.db,"current")?,"coordination_users":ctx.org.users(ctx.db,"coordination")?}),
        ),
        ("GET", ["meeting-topics"]) => topics(ctx),
        ("POST", ["meetings"]) => save(ctx, None),
        ("POST", ["meetings", "batch-agenda"]) => batch(ctx),
        ("PATCH", ["meetings", _]) => save(ctx, Some(mid()?)),
        ("POST", ["meetings", _, "attendance"]) => attendance(ctx, mid()?),
        (_, ["meeting-topic-types" | "meeting-topic-options", ..]) => library::route(ctx, parts),
        ("POST", ["meetings", "bulk-generate"]) => library::bulk(ctx),
        (_, ["meeting-items" | "meetings", _, ..]) => agenda::route(ctx, parts, mid()?),
        _ => err(404, "会议接口不存在"),
    }
}

/// The enclosing write transaction covers all dates, including draft creation.
fn batch(ctx: &Ctx) -> Result<Value> {
    let db = ctx.db;
    let uid = ctx.a.uid()?;
    let org = ctx.org.id;
    let days = ctx.body["dates"]
        .as_array()
        .filter(|v| (1..=62).contains(&v.len()))
        .ok_or_else(|| Error::bad("请选择 1 至 62 个日期"))?;
    let items = ctx.body["items"]
        .as_array()
        .filter(|v| !v.is_empty() && v.len() * days.len() <= 1000)
        .ok_or_else(|| Error::bad("请选择议题，单批最多安排 1000 项"))?;
    let owners: HashSet<i64> = ctx.org.users(db, "coordination")?.iter().map(id).collect();
    let mut presets = vec![];
    let mut ids = vec![];
    for entry in items {
        let key = integer(&entry["option_id"]).ok_or_else(|| Error::bad("议题参数不正确"))?;
        let item = library::preset(ctx, key, org)?
            .ok_or_else(|| Error::bad("议题已失效或不属于当前团队"))?;
        let owner = match &entry["owner_id"] {
            v if v.is_null() || v == "" || v == 0 => {
                integer(&item["owner_id"]).filter(|id| owners.contains(id))
            }
            v => Some(
                integer(v)
                    .filter(|id| owners.contains(id))
                    .ok_or_else(|| Error::bad("责任人已失效或不属于当前团队"))?,
            ),
        };
        if let Some(i) = ids.iter().position(|x| *x == key) {
            presets[i] = (item, owner);
        } else {
            ids.push(key);
            presets.push((item, owner));
        }
    }
    let title = setting(db, "meeting_default_title", "周例会")?;
    let (mut added, mut skipped, mut created) = (0, 0, 0);
    let mut seen = HashSet::new();
    for d in days {
        let day = date(text(&d["date"]))?.to_string();
        if !seen.insert(day.clone()) {
            return err(400, "日期重复");
        }
        let mid = if d["meeting_id"].is_null() || d["meeting_id"] == "" || d["meeting_id"] == 0 {
            if let Some(row)=one(db,"SELECT id FROM meetings WHERE org_unit_id=? AND meeting_date=? AND title=? AND status='draft'
                AND created_by=? ORDER BY id LIMIT 1",params![org,day,title,uid])?{id(&row)}else{
                db.execute("INSERT INTO meetings(meeting_date,title,summary,status,created_by,org_unit_id,created_at)
                     VALUES(?,?,'','draft',?,?,?)",params![day,title,uid,org,now()])?;
                created+=1;
                db.last_insert_rowid()
            }
        } else {
            let key = integer(&d["meeting_id"]).ok_or_else(|| Error::bad("会议编号不正确"))?;
            if count(db,"SELECT count(*) FROM meetings WHERE id=? AND org_unit_id=? AND meeting_date=? AND status NOT IN ('completed','archived')",
                params![key,org,day])?==0{return err(409,format!("{day} 的会议不可编辑，请重新选择"));}
            key
        };
        let mut order = count(
            db,
            "SELECT coalesce(max(sort_order),0)+10 FROM meeting_items WHERE meeting_id=?",
            [mid],
        )?;
        for (row, owner) in &presets {
            if count(db,"SELECT count(*) FROM meeting_items WHERE meeting_id=? AND option_id=? AND deleted_at IS NULL",[mid,id(row)])?>0{
                skipped+=1;continue;
            }
            agenda::add_preset(ctx, mid, row, *owner, order)?;
            order += 10;
            added += 1;
        }
        ctx.audit().log(
            db,
            "meeting.batch_agenda",
            "meeting",
            mid,
            "批量安排预设议题",
            json!({"date":day,"option_ids":ids}),
        )?;
    }
    Ok(
        json!({"message":format!("已安排 {} 天，新增 {created} 场会议、{added} 项议题，跳过 {skipped} 项重复议题",days.len()),
        "added":added,"skipped":skipped,"created":created}),
    )
}
