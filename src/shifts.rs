//! Direct-team machine inventory and atomic multi-day shift planning.
use crate::{api::Ctx, db::*, err, Error, Result};
use chrono::Days;
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::BTreeSet;

fn dates(b: &Value) -> Result<BTreeSet<String>> {
    let values: Vec<&str> = match &b["shift_dates"] {
        Value::String(s) => s
            .split([',', '\n'])
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .collect(),
        Value::Array(days) => days.iter().map(text).collect(),
        Value::Null => vec![],
        _ => return err(400, "排班日期格式不正确"),
    };
    if !values.is_empty() {
        return values
            .into_iter()
            .map(|s| date(s).map(|d| d.to_string()))
            .collect();
    }
    let first = match [text(&b["shift_start_date"]), text(&b["shift_date"])]
        .into_iter()
        .find(|s| !s.is_empty())
    {
        None => today(),
        Some(s) => date(s)?,
    };
    let end = match text(&b["shift_end_date"]) {
        "" => first,
        s => date(s)?,
    };
    let days = (end - first).num_days();
    if days < 0 {
        return err(400, "结束日期不能早于开始日期");
    }
    if days >= 62 {
        return err(400, "一次最多批量处理 62 天");
    }
    Ok((0..=days)
        .map(|i| (first + Days::new(i as u64)).to_string())
        .collect())
}
fn plan(ctx: &Ctx, uid: i64) -> Result<()> {
    let db = ctx.db;
    let b = &ctx.body;
    let dates = dates(b)?;
    let machine = integer(&b["machine_id"]);
    let user = integer(&b["user_id"]);
    let shift = text(&b["shift_type"]);
    if !matches!(shift, "day" | "night") {
        return err(400, "班次类型不正确");
    }
    let default = setting(db, "shift_default_hours", "12")?
        .parse::<f64>()
        .unwrap_or(12.)
        .clamp(0.5, 24.);
    let max = setting(db, "shift_max_daily_hours", "24")?
        .parse::<f64>()
        .unwrap_or(24.)
        .clamp(1., 48.);
    let hours = match &b["hours"] {
        Value::Null => default,
        v if v == "" => default,
        v => v.as_f64().or_else(|| text(v).parse().ok()).unwrap_or(0.),
    };
    if !hours.is_finite() || hours <= 0. || hours > 24. {
        return err(400, "单条排班工时需要在 0 到 24 小时之间");
    }
    if count(
        db,
        "SELECT count(*) FROM machines m JOIN users u ON u.org_unit_id=m.org_unit_id
        WHERE m.org_unit_id=? AND m.id=? AND u.id=? AND u.active=1",
        params![ctx.org.id, machine, user],
    )? != 1
    {
        return err(404, "机台或排班成员不存在");
    }
    let mut errors = Vec::new();
    let existing=rows(db,"SELECT shift_date, sum(hours) AS total, max(machine_id=? AND shift_type=?) AS duplicate
        FROM shifts WHERE user_id=? AND shift_date IN (SELECT value FROM json_each(?)) GROUP BY shift_date",
        params![machine,shift,user,json!(dates)])?;
    if hours > max {
        return err(409, "排班未保存，单日工时超过上限");
    }
    for row in existing {
        let day = text(&row["shift_date"]);
        let total = row["total"].as_f64().unwrap_or(0.) + hours;
        if row["duplicate"] == 1 {
            errors.push(format!("{day} 已有相同机台、成员和班次"));
        } else if total > max {
            errors.push(format!("{day} 累计 {total} 小时，超过上限 {max} 小时"));
        }
    }
    if !errors.is_empty() {
        let mut detail = errors[..errors.len().min(6)].join("；");
        if errors.len() > 6 {
            detail.push_str(&format!("；另有 {} 天冲突", errors.len() - 6));
        }
        return err(409, format!("排班未保存：{detail}"));
    }
    let stamp = now();
    let mut insert=db.prepare_cached("INSERT INTO shifts(machine_id,user_id,shift_type,shift_date,hours,note,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)")?;
    for day in &dates {
        insert.execute(params![
            machine,
            user,
            shift,
            day,
            hours,
            text(&b["note"]),
            uid,
            stamp
        ])?;
    }
    ctx.audit().log(
        db,
        "shift.create",
        "shift",
        (dates.len() == 1).then(|| db.last_insert_rowid()),
        "排班已保存",
        json!({"dates":dates,"count":dates.len(),"user_id":user}),
    )
}
fn dashboard(ctx: &Ctx) -> Result<Value> {
    let target = ctx.dashboard_target()?;
    let db = ctx.db;
    let c = ctx.call;
    let filter =
        "FROM shifts s JOIN users u ON u.id=s.user_id LEFT JOIN machines m ON m.id=s.machine_id
        WHERE (?1='' OR s.shift_date>=?1) AND (?2='' OR s.shift_date<=?2)
        AND ((?3 IS NULL AND u.org_unit_id=?4) OR u.id=?3)";
    let args = params![c.q("from"), c.q("to"), target, ctx.org.id];
    let users=rows(db,&format!("SELECT u.id,u.display_name,sum(s.hours) AS hours,count(*) AS shift_count {filter} GROUP BY u.id ORDER BY hours DESC"),args)?;
    let machines=rows(db,&format!("SELECT m.name AS machine_name,sum(s.hours) AS hours,count(*) AS shift_count {filter} GROUP BY m.id ORDER BY m.name"),args)?;
    let details = if c.q("include_details") == "1" && !ctx.a.user.is_null() {
        rows(db,&format!("SELECT s.id,s.user_id,s.shift_date,s.shift_type,s.hours,s.note,m.name AS machine_name {filter}
          AND s.user_id=?5 ORDER BY s.shift_date DESC,s.id DESC"),params![c.q("from"),c.q("to"),target,ctx.org.id,target.unwrap_or(ctx.a.uid()?)])?
    } else {
        vec![]
    };
    Ok(json!({"by_user":users,"by_machine":machines,"details":details}))
}
pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    if parts[0] == "dashboards" {
        return dashboard(ctx);
    }
    let db = ctx.db;
    let org = ctx.org.id;
    let machine = parts[0] == "machines";
    let mut out = json!({});
    let method = ctx.call.method.as_str();
    if method != "GET" {
        let uid = ctx.a.admin()?;
        let key = parts
            .get(1)
            .map(|s| s.parse::<i64>().map_err(|_| Error::bad("记录编号无效")))
            .transpose()?
            .unwrap_or(0);
        let msg = match (method, machine) {
            ("POST", true) => {
                let name = text(&ctx.body["name"]);
                if name.is_empty() {
                    return err(400, "机台名称不能为空");
                }
                if db.execute("INSERT INTO machines(org_unit_id,name,description) VALUES(?,?,?) ON CONFLICT DO NOTHING",
                    params![org,name,text(&ctx.body["description"])])?==0{return err(400,"当前团队已存在同名机台");}
                ctx.audit().log(
                    db,
                    "machine.create",
                    "machine",
                    db.last_insert_rowid(),
                    "机台已创建",
                    json!({"name":name,"org_unit_id":org}),
                )?;
                "机台已创建"
            }
            ("DELETE", true) => {
                let old = one(
                    db,
                    "SELECT name FROM machines WHERE id=? AND org_unit_id=?",
                    [key, org],
                )?
                .ok_or_else(|| Error(404, "机台不存在".into()))?;
                let deleted = db.execute("DELETE FROM shifts WHERE machine_id=?", [key])?;
                db.execute(
                    "DELETE FROM machines WHERE id=? AND org_unit_id=?",
                    [key, org],
                )?;
                ctx.audit().log(
                    db,
                    "machine.delete",
                    "machine",
                    key,
                    "机台已删除",
                    json!({"name":old["name"],"deleted_shifts":deleted}),
                )?;
                "机台已删除"
            }
            ("POST", false) => {
                plan(ctx, uid)?;
                "排班已保存"
            }
            ("DELETE", false) => {
                let old=one(db,"SELECT s.shift_date,s.user_id FROM shifts s JOIN users u ON u.id=s.user_id WHERE s.id=? AND u.org_unit_id=?",[key,org])?
                    .ok_or_else(||Error(404,"排班不存在".into()))?;
                db.execute("DELETE FROM shifts WHERE id=?", [key])?;
                ctx.audit()
                    .log(db, "shift.delete", "shift", key, "排班已删除", old)?;
                "排班已删除"
            }
            _ => return err(405, "不支持该操作"),
        };
        out["message"] = json!(msg);
    }
    if machine {
        out["machines"] = json!(rows(
            db,
            "SELECT * FROM machines WHERE org_unit_id=? ORDER BY name",
            [org]
        )?);
    } else {
        let (from, to) = if method == "GET" {
            out["users"] = json!(ctx.org.users(db, "current")?);
            (ctx.call.q("from"), ctx.call.q("to"))
        } else {
            ("", "")
        };
        out["shifts"]=json!(rows(db,"SELECT s.*,u.display_name,m.name AS machine_name FROM shifts s JOIN users u ON u.id=s.user_id
            JOIN machines m ON m.id=s.machine_id WHERE u.org_unit_id=?1 AND (?2='' OR s.shift_date>=?2) AND (?3='' OR s.shift_date<=?3)
            ORDER BY s.shift_date DESC,m.name,s.shift_type",params![org,from,to])?);
    }
    Ok(out)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn dates_are_unique_and_calendar_valid() {
        assert_eq!(
            dates(&json!({"shift_dates":"2028-02-29,2028-02-29\n2028-03-01"}))
                .unwrap()
                .len(),
            2
        );
        assert!(dates(&json!({"shift_dates":["2027-02-29"]})).is_err());
        assert!(
            dates(&json!({"shift_start_date":"2026-01-01","shift_end_date":"2026-03-04"})).is_err()
        );
    }
}
