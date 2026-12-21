//! Topic templates belong to one team. Owners may be coordinated across its subtree.
use super::*;
use chrono::{Datelike, Days, NaiveDate};

pub(super) fn preset(ctx: &Ctx, key: i64, org: i64) -> Result<Option<Value>> {
    one(ctx.db,"SELECT o.*,t.name AS type_name FROM meeting_topic_options o JOIN meeting_topic_types t ON t.id=o.type_id
        WHERE o.id=? AND o.active=1 AND t.active=1 AND t.org_unit_id=?",[key,org])
}

pub(super) fn owner(ctx: &Ctx, requested: &Value, default: &Value) -> Result<Option<i64>> {
    let explicit = !requested.is_null() && requested != "" && requested != 0 && requested != "0";
    let key = if explicit {
        integer(requested).ok_or_else(|| Error::bad("责任人数据不正确"))?
    } else if let Some(n) = integer(default) {
        n
    } else {
        return Ok(None);
    };
    if count(ctx.db,"SELECT count(*) FROM users WHERE id=? AND active=1 AND org_unit_id IN (SELECT value FROM json_each(?))",
        params![key,json!(ctx.org.visible)])?==1 {return Ok(Some(key))}
    if explicit {
        return err(400, "责任人不属于当前团队或下级团队");
    }
    Ok(None)
}
pub(super) fn duration(v: &Value) -> i64 {
    integer(v).filter(|n| *n != 0).unwrap_or(10).clamp(1, 180)
}

fn rule(v: &Value) -> Result<(&'static str, String, i64)> {
    let input = text(&v["recurrence_rule"]);
    let (kind, raw) = if input.is_empty() {
        let value = &v["recurrence_value"];
        (
            text(&v["recurrence_type"]),
            if value.is_null() || value == "" {
                integer(&v["recurrence_weeks"]).unwrap_or(1).to_string()
            } else if let Some(n) = integer(value) {
                n.to_string()
            } else {
                text(value).to_owned()
            },
        )
    } else {
        let (k, val) = input.split_once(':').unwrap_or(("weekly", input));
        (k, val.to_owned())
    };
    if kind == "monthly_week" {
        if !matches!(
            raw.as_str(),
            "first" | "second" | "third" | "fourth" | "penultimate" | "last"
        ) {
            return err(400, "月度生成规则不合法");
        }
        return Ok(("monthly_week", raw, 1));
    }
    let n = raw
        .parse::<i64>()
        .map_err(|_| Error::bad("周次规则不合法"))?
        .clamp(1, 4);
    Ok(("weekly", n.to_string(), n))
}
fn applies(option: &Value, offset: i64, day: NaiveDate) -> bool {
    if option["recurrence_type"] != "monthly_week" {
        return offset
            % integer(&option["recurrence_weeks"])
                .unwrap_or(1)
                .clamp(1, 4)
            == 0;
    }
    let nth = day.day0() / 7 + 1;
    let same_month = |n| {
        day.checked_add_days(Days::new(n))
            .is_some_and(|d| d.month() == day.month())
    };
    match text(&option["recurrence_value"]) {
        "first" => nth == 1,
        "second" => nth == 2,
        "third" => nth == 3,
        "fourth" => nth == 4,
        "last" => !same_month(7),
        "penultimate" => same_month(7) && !same_month(14),
        _ => false,
    }
}

pub(super) fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    ctx.a.admin()?;
    let org = ctx.org.id;
    let db = ctx.db;
    let b = &ctx.body;
    let parse_key = |s: &str| s.parse::<i64>().map_err(|_| Error::bad("议题编号不正确"));
    let (action, entity, key, message, meta) = match (ctx.call.method.as_str(), parts) {
        ("POST", ["meeting-topic-types"]) => {
            let name = text(&b["name"]);
            if name.is_empty() {
                return err(400, "议题类型名称不能为空");
            }
            let color = b["color"]
                .as_str()
                .filter(|c| !c.is_empty())
                .unwrap_or("#3370ff");
            if db.execute("INSERT INTO meeting_topic_types(org_unit_id,name,color,sort_order,active) VALUES(?,?,?,?,1) ON CONFLICT(org_unit_id,name) DO NOTHING",
                params![org,name,color,integer(&b["sort_order"]).unwrap_or(0)])?==0 {return err(400,"当前团队已存在同名议题类型")}
            (
                "meeting_topic_type.create",
                "meeting_topic_type",
                db.last_insert_rowid(),
                "议题类型已创建",
                json!({"name":name,"org_unit_id":org}),
            )
        }
        ("DELETE", ["meeting-topic-types", key]) => {
            let key = parse_key(key)?;
            if db.execute(
                "UPDATE meeting_topic_types SET active=0 WHERE id=? AND org_unit_id=? AND active=1",
                [key, org],
            )? == 0
            {
                return err(404, "议题类型不存在");
            }
            db.execute(
                "UPDATE meeting_topic_options SET active=0 WHERE type_id=?",
                [key],
            )?;
            (
                "meeting_topic_type.delete",
                "meeting_topic_type",
                key,
                "议题类型已删除",
                json!({}),
            )
        }
        ("DELETE", ["meeting-topic-options", key]) => {
            let key = parse_key(key)?;
            if preset(ctx, key, org)?.is_none() {
                return err(404, "当前团队下未找到该预设议题");
            }
            db.execute(
                "UPDATE meeting_topic_options SET active=0 WHERE id=?",
                [key],
            )?;
            (
                "meeting_topic_option.delete",
                "meeting_topic_option",
                key,
                "预设议题已删除",
                json!({}),
            )
        }
        ("POST", ["meeting-topic-options"]) | ("PATCH", ["meeting-topic-options", _]) => {
            let existing = parts.get(1).map(|key| parse_key(key)).transpose()?;
            let mut values = if let Some(key) = existing {
                preset(ctx, key, org)?
                    .ok_or_else(|| Error(404, "当前团队下未找到该预设议题".into()))?
            } else {
                json!({"active":1})
            };
            let mut fields = Vec::new();
            for field in [
                "type_id",
                "title",
                "default_detail",
                "owner_id",
                "sort_order",
                "active",
                "duration_minutes",
                "expected_output",
                "materials",
            ] {
                if let Some(v) = b.get(field) {
                    values[field] = v.clone();
                    fields.push(field);
                }
            }
            let changed = [
                "recurrence_rule",
                "recurrence_type",
                "recurrence_value",
                "recurrence_weeks",
            ]
            .into_iter()
            .any(|k| b.get(k).is_some());
            if !changed && fields.is_empty() {
                return err(400, "没有可更新字段");
            }
            let (kind, value, weeks) = rule(if changed { b } else { &values })?;
            let tid = integer(&values["type_id"]).unwrap_or_default();
            if count(db,"SELECT count(*) FROM meeting_topic_types WHERE id=? AND org_unit_id=? AND active=1",[tid,org])?==0{
                return err(404,"当前团队下未找到该议题类型")
            }
            let title = text(&values["title"]);
            if title.is_empty() {
                return err(400, "议题标题不能为空");
            }
            let who = owner(ctx, &b["owner_id"], &Value::Null)?;
            let who = if b.get("owner_id").is_some() {
                who
            } else {
                integer(&values["owner_id"])
            };
            let order = integer(&values["sort_order"]).unwrap_or(0);
            let active = values["active"] != false && integer(&values["active"]) != Some(0);
            let duration = duration(&values["duration_minutes"]);
            let detail = text(&values["default_detail"]);
            let output = text(&values["expected_output"]);
            let materials = text(&values["materials"]);
            if let Some(key) = existing {
                db.execute("UPDATE meeting_topic_options SET type_id=?,title=?,default_detail=?,owner_id=?,recurrence_weeks=?,recurrence_type=?,recurrence_value=?,sort_order=?,active=?,duration_minutes=?,expected_output=?,materials=? WHERE id=?",
                    params![tid,title,detail,who,weeks,kind,value,order,active,duration,output,materials,key])?;
                (
                    "meeting_topic_option.update",
                    "meeting_topic_option",
                    key,
                    "预设议题已更新",
                    json!({"fields":fields,"recurrence_type":kind,"recurrence_value":value}),
                )
            } else {
                db.execute("INSERT INTO meeting_topic_options(type_id,title,default_detail,owner_id,recurrence_weeks,recurrence_type,recurrence_value,sort_order,active,duration_minutes,expected_output,materials) VALUES(?,?,?,?,?,?,?,?,1,?,?,?)",
                    params![tid,title,detail,who,weeks,kind,value,order,duration,output,materials])?;
                (
                    "meeting_topic_option.create",
                    "meeting_topic_option",
                    db.last_insert_rowid(),
                    "议题选项已创建",
                    json!({"title":title,"recurrence_type":kind,"recurrence_value":value}),
                )
            }
        }
        _ => return err(404, "议题库接口不存在"),
    };
    ctx.audit().log(db, action, entity, key, message, meta)?;
    let mut out = topics(ctx)?;
    out["message"] = json!(message);
    Ok(out)
}

pub(super) fn bulk(ctx: &Ctx) -> Result<Value> {
    let uid = ctx.a.admin()?;
    let b = &ctx.body;
    let db = ctx.db;
    let day = match text(&b["start_date"]) {
        "" => today(),
        v => date(v)?,
    };
    let start = day - Days::new(day.weekday().num_days_from_monday() as u64);
    let weeks = integer(&b["weeks"])
        .unwrap_or(limit(db, "meeting_bulk_default_weeks", 4, 1, 52)?)
        .clamp(1, 52);
    let default = setting(db, "meeting_default_title", "周例会")?;
    let title = match text(&b["title"]) {
        "" => &default,
        s => s,
    };
    let summary = match text(&b["summary"]) {
        "" => "按预设议题自动生成",
        s => s,
    };
    let time = text(&b["start_time"]);
    if !time_valid(time) {
        return err(400, "会议开始时间格式不正确");
    }
    let org = ctx.org.id;
    let options=rows(db,"SELECT o.*,t.name AS type_name FROM meeting_topic_options o JOIN meeting_topic_types t ON t.id=o.type_id
        WHERE o.active=1 AND t.active=1 AND t.org_unit_id=? ORDER BY o.sort_order,o.id",[org])?;
    if options.is_empty() {
        return err(400, "请先维护预设议题");
    }
    let owners: HashSet<_> = ctx.org.users(db, "coordination")?.iter().map(id).collect();
    let (mut created, mut added) = (0, 0);
    for offset in 0..weeks {
        let day = start + Days::new(7 * offset as u64);
        if day.year() > 9999 {
            return err(400, "日期超出可生成范围");
        }
        let mid=if let Some(m)=one(db,"SELECT id,status FROM meetings WHERE meeting_date=? AND org_unit_id=? ORDER BY id LIMIT 1",params![day.to_string(),org])?{
            if locked(&m){continue}
            id(&m)
        }else{
            db.execute("INSERT INTO meetings(meeting_date,start_time,title,summary,status,created_by,org_unit_id,created_at)
                VALUES(?,?,?,?,'scheduled',?,?,?)",params![day.to_string(),(!time.is_empty()).then_some(time),title,summary,uid,org,now()])?;
            created+=1;db.last_insert_rowid()
        };
        for option in &options {
            if !applies(option, offset, day)
                || count(
                    db,
                    "SELECT count(*) FROM meeting_items WHERE meeting_id=? AND option_id=?",
                    [mid, id(option)],
                )? > 0
            {
                continue;
            }
            let who = integer(&option["owner_id"]).filter(|key| owners.contains(key));
            agenda::add_preset(
                ctx,
                mid,
                option,
                who,
                integer(&option["sort_order"]).unwrap_or(0),
            )?;
            added += 1;
        }
    }
    ctx.audit().log(
        db,
        "meeting.bulk_generate",
        "meeting",
        None,
        "周例会已批量生成",
        json!({"weeks":weeks,"created_meetings":created,"created_items":added}),
    )?;
    Ok(json!({"message":format!("已生成 {created} 场会议、{added} 个议题"),"meetings":list(ctx)?}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn weekly_and_monthly_rules() {
        let last = json!({"recurrence_type":"monthly_week","recurrence_value":"last"});
        let previous = json!({"recurrence_type":"monthly_week","recurrence_value":"penultimate"});
        let day = date("2028-01-24").unwrap();
        assert!(applies(&previous, 3, day));
        assert!(!applies(&last, 3, day));
        assert!(applies(&last, 4, day + Days::new(7)));
        assert!(applies(&last, 8, date("2028-02-28").unwrap()));
        assert!(applies(&json!({"recurrence_weeks":2}), 2, day));
        assert!(!applies(&json!({"recurrence_weeks":2}), 3, day));
        assert!(rule(&json!({"recurrence_rule":"monthly_week:invalid"})).is_err());
    }
}
