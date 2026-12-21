//! Agenda writes run inside the request's SQLite transaction.
use super::*;

fn editable(m: &Value) -> Result<()> {
    if locked(m) {
        return err(400, "已结束会议内容已锁定，请先重新开启");
    }
    Ok(())
}
fn target(ctx: &Ctx, mid: i64) -> Result<Value> {
    let m = one(
        ctx.db,
        "SELECT * FROM meetings WHERE id=? AND org_unit_id IN (SELECT value FROM json_each(?))",
        params![mid, json!(ctx.org.visible)],
    )?
    .ok_or_else(|| Error(404, "记录不存在或无权访问".into()))?;
    editable(&m)?;
    Ok(m)
}
fn next_order(ctx: &Ctx, mid: i64) -> Result<i64> {
    count(
        ctx.db,
        "SELECT coalesce(max(sort_order),0)+10 FROM meeting_items WHERE meeting_id=?",
        [mid],
    )
}
pub(super) fn add_preset(
    ctx: &Ctx,
    mid: i64,
    row: &Value,
    who: Option<i64>,
    order: i64,
) -> Result<()> {
    let kind = integer(&row["type_id"]).ok_or_else(Error::internal)?;
    let uid = ctx.a.uid()?;
    ctx.db.execute("INSERT INTO meeting_items(meeting_id,section,title,detail,minutes,owner_id,status,created_by,created_at,type_id,
        option_id,sort_order,duration_minutes,expected_output,materials) VALUES(?,?,?,?,'',?,'todo',?,?,?,?,?,?,?,?)",
        params![mid,text(&row["type_name"]),text(&row["title"]),text(&row["default_detail"]),who,uid,now(),kind,id(row),order,
        library::duration(&row["duration_minutes"]),text(&row["expected_output"]),text(&row["materials"])])?;
    topic(ctx, mid, kind, uid)
}

fn presets(ctx: &Ctx, mid: i64, org: i64) -> Result<String> {
    let items = ctx.body["items"]
        .as_array()
        .filter(|v| (1..=100).contains(&v.len()))
        .ok_or_else(|| Error::bad("请选择 1 至 100 个预设议题"))?;
    let mut order = next_order(ctx, mid)?;
    let mut seen = HashSet::new();
    let (mut added, mut skipped) = (0, 0);
    for entry in items {
        let Some(key) = integer(&entry["option_id"]) else {
            continue;
        };
        if !seen.insert(key) {
            continue;
        }
        let Some(option) = library::preset(ctx, key, org)? else {
            skipped += 1;
            continue;
        };
        if count(ctx.db,"SELECT count(*) FROM meeting_items WHERE option_id=? AND meeting_id=? AND deleted_at IS NULL",[key,mid])?>0{
            skipped+=1;continue
        }
        let who = library::owner(ctx, &entry["owner_id"], &option["owner_id"])?;
        add_preset(ctx, mid, &option, who, order)?;
        order += 10;
        added += 1;
    }
    if seen.is_empty() {
        return err(400, "没有可添加的预设议题");
    }
    if added == 0 {
        return err(409, "所选议题已加入或已失效，请刷新后重新选择");
    }
    ctx.audit().log(
        ctx.db,
        "meeting.agenda_options_add",
        "meeting",
        mid,
        "批量加入预设议题",
        json!({"added":added,"skipped":skipped}),
    )?;
    let mut msg = format!("已加入 {added} 个议题");
    if skipped > 0 {
        msg.push_str(&format!("，跳过 {skipped} 个重复或失效议题"))
    }
    Ok(msg)
}

fn create(ctx: &Ctx, mid: i64, org: i64) -> Result<String> {
    let uid = ctx.a.uid()?;
    let b = &ctx.body;
    let db = ctx.db;
    let option = integer(&b["option_id"]).filter(|n| *n != 0);
    let mut kind = integer(&b["type_id"]).filter(|n| *n != 0);
    let preset = if let Some(key) = option {
        if ctx.a.user["role"] != "admin" {
            return err(403, "普通成员只能添加自定义议题");
        }
        let row = library::preset(ctx, key, org)?.ok_or_else(|| Error::bad("预设议题不可用"))?;
        kind = integer(&row["type_id"]);
        row
    } else if let Some(key) = kind {
        one(db,"SELECT name AS type_name FROM meeting_topic_types WHERE id=? AND org_unit_id=? AND active=1",[key,org])?
            .ok_or_else(||Error::bad("议题类型不可用"))?
    } else {
        json!({})
    };
    let section = preset["type_name"]
        .as_str()
        .or(b["section"].as_str())
        .filter(|s| !s.is_empty())
        .unwrap_or("议题");
    let field = |key: &str, fallback: &str| {
        if text(&b[key]).is_empty() {
            text(&preset[fallback])
        } else {
            text(&b[key])
        }
    };
    let title = field("title", "title");
    if title.is_empty() {
        return err(400, "议题标题不能为空");
    }
    let who = library::owner(ctx, &b["owner_id"], &preset["owner_id"])?;
    let status = match text(&b["status"]) {
        "" => "todo",
        v => v,
    };
    let duration = library::duration(if integer(&b["duration_minutes"]).is_some() {
        &b["duration_minutes"]
    } else {
        &preset["duration_minutes"]
    });
    let due = b["due_date"].as_str().filter(|s| !s.is_empty());
    db.execute("INSERT INTO meeting_items(meeting_id,section,title,detail,minutes,owner_id,status,due_date,created_by,created_at,type_id,
        option_id,sort_order,duration_minutes,expected_output,materials) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        params![mid,section,title,field("detail","default_detail"),text(&b["minutes"]),who,status,due,uid,now(),kind,option,next_order(ctx,mid)?,
        duration,field("expected_output","expected_output"),field("materials","materials")])?;
    let key = db.last_insert_rowid();
    if let Some(t) = kind {
        topic(ctx, mid, t, uid)?
    }
    ctx.audit().log(
        db,
        "meeting_item.create",
        "meeting_item",
        key,
        "会议议题已添加",
        json!({"meeting_id":mid,"title":title}),
    )?;
    Ok("议题已添加".into())
}

fn update(ctx: &Ctx, key: i64) -> Result<String> {
    let b = &ctx.body;
    let db = ctx.db;
    let mut changed = Vec::new();
    for field in [
        "minutes",
        "detail",
        "open_issues",
        "next_steps",
        "status",
        "owner_id",
        "due_date",
        "duration_minutes",
        "expected_output",
        "materials",
        "sort_order",
    ] {
        let Some(v) = b.get(field) else { continue };
        use rusqlite::types::Value as Sql;
        let value: Sql = match field {
            "owner_id" => library::owner(ctx, v, &Value::Null)?.into(),
            "due_date" if v == "" => Sql::Null,
            "duration_minutes" => library::duration(v).into(),
            "sort_order" => integer(v)
                .ok_or_else(|| Error::bad("排序参数不正确"))?
                .into(),
            _ if v.is_string() => Sql::Text(v.as_str().unwrap_or_default().into()),
            _ if v.is_null() && field != "status" => Sql::Null,
            _ => return err(400, "议题内容格式不正确"),
        };
        db.execute(
            &format!("UPDATE meeting_items SET {field}=? WHERE id=?"),
            params![value, key],
        )?;
        changed.push(field);
    }
    if changed.is_empty() {
        return err(400, "没有可更新字段");
    }
    ctx.audit().log(
        db,
        "meeting_item.update",
        "meeting_item",
        key,
        "会议议题及纪要已更新",
        json!({"fields":changed}),
    )?;
    Ok("会议纪要已保存".into())
}

fn reorder(ctx: &Ctx, mid: i64) -> Result<String> {
    let ids = ctx.body["item_ids"]
        .as_array()
        .filter(|v| !v.is_empty())
        .ok_or_else(|| Error::bad("没有可排序的议题"))?
        .iter()
        .map(|v| integer(v).ok_or_else(|| Error::bad("议题排序数据不正确")))
        .collect::<Result<Vec<_>>>()?;
    let all: HashSet<_> = rows(
        ctx.db,
        "SELECT id FROM meeting_items WHERE meeting_id=? AND deleted_at IS NULL",
        [mid],
    )?
    .iter()
    .map(id)
    .collect();
    if all.len() != ids.len() || ids.iter().copied().collect::<HashSet<_>>() != all {
        return err(400, "议题排序列表不完整，请刷新后重试");
    }
    for (i, key) in ids.iter().enumerate() {
        ctx.db.execute(
            "UPDATE meeting_items SET sort_order=? WHERE id=?",
            params![(i + 1) * 10, key],
        )?;
    }
    ctx.audit().log(
        ctx.db,
        "meeting_items.reorder",
        "meeting",
        mid,
        "会议议题顺序已调整",
        json!({"item_ids":ids}),
    )?;
    Ok("议题顺序已保存".into())
}

fn assign(ctx: &Ctx, mid: i64, org: i64) -> Result<String> {
    let uid = ctx.a.admin()?;
    let raw = &ctx.body["topic_type_ids"];
    let keys: Vec<i64> = if let Some(s) = raw.as_str() {
        s.split(',')
            .filter_map(|part| part.trim().parse().ok())
            .collect()
    } else {
        raw.as_array()
            .into_iter()
            .flatten()
            .filter_map(integer)
            .collect()
    };
    ctx.db
        .execute("DELETE FROM meeting_topic_links WHERE meeting_id=?", [mid])?;
    for (i, key) in keys.iter().enumerate() {
        ctx.db.execute("INSERT OR IGNORE INTO meeting_topic_links(meeting_id,type_id,sort_order,created_by,created_at)
            SELECT ?,id,?,?,? FROM meeting_topic_types WHERE id=? AND org_unit_id=? AND active=1",params![mid,i,uid,now(),key,org])?;
    }
    ctx.audit().log(
        ctx.db,
        "meeting.topics_update",
        "meeting",
        mid,
        "会议主题已更新",
        json!({"topic_type_ids":keys}),
    )?;
    Ok("会议主题已更新".into())
}

/// Copy the plan but never duplicate minutes, completion state or open issues.
fn duplicate(ctx: &Ctx, source: &Value, mid: i64, carry: bool) -> Result<i64> {
    let uid = ctx.a.uid()?;
    let order = if carry {
        next_order(ctx, mid)?
    } else {
        integer(&source["sort_order"]).unwrap_or(0)
    };
    ctx.db.execute("INSERT INTO meeting_items(meeting_id,section,title,detail,minutes,owner_id,status,due_date,created_by,created_at,
        type_id,option_id,sort_order,duration_minutes,expected_output,materials,carried_from_id)
        SELECT ?,section,title,coalesce(detail,''),'',owner_id,'todo',CASE WHEN ? THEN due_date END,?,?,type_id,option_id,?,
        coalesce(duration_minutes,10),coalesce(expected_output,''),coalesce(materials,''),id FROM meeting_items WHERE id=?",
        params![mid,carry,uid,now(),order,id(source)])?;
    let key = ctx.db.last_insert_rowid();
    if let Some(t) = integer(&source["type_id"]) {
        topic(ctx, mid, t, uid)?
    }
    Ok(key)
}
fn copy(ctx: &Ctx, m: &Value) -> Result<String> {
    ctx.a.admin()?;
    let mid = id(m);
    let previous = one(
        ctx.db,
        "SELECT id FROM meetings WHERE meeting_date<? AND org_unit_id=?
        ORDER BY (title=?) DESC,meeting_date DESC,id DESC LIMIT 1",
        params![
            text(&m["meeting_date"]),
            m["org_unit_id"],
            text(&m["title"])
        ],
    )?
    .ok_or_else(|| Error::bad("没有可沿用的历史会议"))?;
    let mut copied = 0;
    for item in rows(ctx.db,"SELECT id,type_id,title,sort_order FROM meeting_items WHERE meeting_id=? AND deleted_at IS NULL ORDER BY sort_order,id",[id(&previous)])?{
        if count(ctx.db,"SELECT count(*) FROM meeting_items WHERE meeting_id=? AND title=? AND deleted_at IS NULL",params![mid,text(&item["title"])])?>0{continue}
        duplicate(ctx,&item,mid,false)?;
        copied+=1;
    }
    ctx.audit().log(
        ctx.db,
        "meeting.copy_agenda",
        "meeting",
        mid,
        "已沿用上场会议议题",
        json!({"source_meeting_id":id(&previous),"copied":copied}),
    )?;
    Ok(format!("已沿用 {copied} 个议题"))
}

fn carry_forward(ctx: &Ctx, item: &Value) -> Result<String> {
    let target=one(ctx.db,"SELECT id FROM meetings WHERE meeting_date>? AND org_unit_id=? AND status NOT IN ('completed','archived')
        ORDER BY meeting_date,id LIMIT 1",params![text(&item["meeting_date"]),item["org_unit_id"]])?
        .ok_or_else(||Error::bad("暂无下一场可承接的会议，请先创建会议"))?;
    let mid = id(&target);
    if count(ctx.db,"SELECT count(*) FROM meeting_items WHERE meeting_id=? AND (carried_from_id=? OR title=?) AND deleted_at IS NULL",params![mid,id(item),text(&item["title"])])?>0{
        return err(400,"该议题已经顺延到下一场会议")
    }
    let key = duplicate(ctx, item, mid, true)?;
    ctx.audit().log(
        ctx.db,
        "meeting_item.carry_forward",
        "meeting_item",
        key,
        "议题已顺延到下一场会议",
        json!({"source_item_id":id(item),"target_meeting_id":mid}),
    )?;
    Ok("议题已顺延到下一场会议".into())
}
fn change_item(ctx: &Ctx, parts: &[&str], key: i64) -> Result<String> {
    let uid = ctx.a.uid()?;
    let db = ctx.db;
    let item=one(db,"SELECT i.id,i.title,i.type_id,i.sort_order,m.status,m.meeting_date,m.org_unit_id FROM meeting_items i
        JOIN meetings m ON m.id=i.meeting_id WHERE i.id=? AND i.deleted_at IS NULL AND m.org_unit_id IN (SELECT value FROM json_each(?))",
        params![key,json!(ctx.org.visible)])?.ok_or_else(||Error(404,"议题不存在".into()))?;
    if let ("POST", ["meeting-items", _, "carry-forward"]) = (ctx.call.method.as_str(), parts) {
        return carry_forward(ctx, &item);
    }
    editable(&item)?;
    match (ctx.call.method.as_str(), parts) {
        ("PATCH", ["meeting-items", _]) => update(ctx, key),
        ("DELETE", ["meeting-items", _]) => {
            db.execute(
                "UPDATE meeting_items SET deleted_at=?,deleted_by=? WHERE id=?",
                params![now(), uid, key],
            )?;
            db.execute("INSERT INTO recycle_bin(entity_type,entity_id,title,payload,deleted_by,deleted_at,status) VALUES('meeting_item',?,?,'{}',?,?,'deleted')",
                params![key,text(&item["title"]),uid,now()])?;
            ctx.audit().log(
                db,
                "meeting_item.delete",
                "meeting_item",
                key,
                "会议议题已移入回收站",
                json!({}),
            )?;
            Ok("会议议题已移入回收站".into())
        }
        _ => err(404, "议题接口不存在"),
    }
}
pub(super) fn route(ctx: &Ctx, parts: &[&str], key: i64) -> Result<Value> {
    let msg = if parts[0] == "meeting-items" {
        change_item(ctx, parts, key)?
    } else {
        let m = target(ctx, key)?;
        let org = integer(&m["org_unit_id"]).ok_or_else(Error::internal)?;
        match (ctx.call.method.as_str(), parts) {
            ("PATCH", ["meetings", _, "topics"]) => assign(ctx, key, org)?,
            ("POST", ["meetings", _, "copy-agenda"]) => copy(ctx, &m)?,
            ("POST", ["meetings", _, "agenda-options"]) => presets(ctx, key, org)?,
            ("POST", ["meetings", _, "items"]) => create(ctx, key, org)?,
            ("POST", ["meetings", _, "items", "reorder"]) => reorder(ctx, key)?,
            _ => return err(404, "会议接口不存在"),
        }
    };
    Ok(json!({"message":msg,"meetings":list(ctx)?}))
}
