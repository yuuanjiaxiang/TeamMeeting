//! A daily snapshot belongs to a chain. Carryover is automatic, and does not
//! count as a human progress update. A deleted latest snapshot ends the chain.
use crate::{api::Ctx, db::*, err, org::id, Error, Result};
use chrono::{Datelike, Days, NaiveDate};
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::HashSet;

const TEAM: &str = "((?1 IS NULL AND u.org_unit_id=?2) OR u.id=?1)";
const ELIGIBLE: &str = "coalesce(t.include_in_morning,1)=1";
const USERS: &str = "FROM users u LEFT JOIN user_types t ON t.key=u.user_type";
const ITEMS:&str="FROM morning_items i JOIN users u ON u.id=i.owner_id LEFT JOIN user_types t ON t.key=u.user_type";
const PERSONAL:&str="LEFT JOIN users updater ON updater.id=i.updated_by LEFT JOIN morning_items root ON root.id=coalesce(i.root_id,i.id)";
const COLUMNS:&str="i.*,u.display_name AS owner_name,u.username AS owner_account,updater.display_name AS updated_by_name,
    coalesce(root.item_date,i.item_date) AS start_date";
const MANUAL: &str = "(i.carry_from_id IS NULL OR i.version>1 OR i.updated_at<>i.created_at)";

fn day(s: &str) -> Result<NaiveDate> {
    if s.is_empty() {
        Ok(today())
    } else {
        date(s)
    }
}
fn previous(d: NaiveDate) -> String {
    (d - Days::new(match d.weekday().num_days_from_monday() {
        0 => 3,
        6 => 2,
        _ => 1,
    }))
    .to_string()
}
fn workdays(from: NaiveDate, to: NaiveDate) -> i64 {
    let n = (to - from).num_days().max(0);
    let first = i64::from(from.weekday().num_days_from_monday());
    n / 7 * 5 + (1..=n % 7).filter(|k| (first + k) % 7 < 5).count() as i64
}
fn flags(item: &mut Value, cutoff: NaiveDate) {
    let last = date(text(&item["last_progress_date"]))
        .or_else(|_| date(text(&item["item_date"])))
        .unwrap_or(cutoff);
    let idle = workdays(last, cutoff);
    let active = item["status"] != "done";
    let due = date(text(&item["due_date"])).ok();
    item["last_progress_date"] = json!(last.to_string());
    item["idle_workdays"] = json!(idle);
    item["needs_attention"] =
        json!(active && (item["status"] == "risk" || !text(&item["blocker"]).is_empty()));
    item["is_overdue"] = json!(active && due.is_some_and(|d| d < cutoff));
    item["due_today"] = json!(active && due == Some(cutoff));
    item["is_stale"] = json!(active && idle >= 3);
}
fn duration(item: &mut Value) {
    let span = match (
        date(text(&item["item_date"])),
        date(text(&item["start_date"])),
    ) {
        (Ok(end), Ok(start)) => (end - start).num_days() + 1,
        _ => 1,
    };
    item["duration_days"] = json!(span);
}
fn report(ctx: &Ctx) -> Result<Value> {
    let (start, end) = (day(ctx.call.q("from"))?, day(ctx.call.q("to"))?);
    if !(0..93).contains(&(end - start).num_days()) || end > today() {
        return err(400, "请选择截至今天的 1 到 93 天");
    }
    let mut list=rows(ctx.db,&format!("WITH history AS (
        SELECT i.*,coalesce(i.root_id,i.id) AS chain_id,u.display_name AS owner_name,u.username AS owner_account,u.morning_sort_order,
            i.active=1 AND {MANUAL} AS manual_update {ITEMS} WHERE u.active=1 AND i.item_date<=?1 AND {ELIGIBLE} AND u.org_unit_id=?2
        ), ranked AS (
            SELECT *,row_number() OVER (PARTITION BY chain_id ORDER BY item_date DESC,id DESC) AS position,
                min(item_date) OVER (PARTITION BY chain_id) AS start_date,
                max(CASE WHEN manual_update THEN item_date END) OVER (PARTITION BY chain_id) AS last_progress_date,
                sum(manual_update AND item_date>=?3) OVER (PARTITION BY chain_id) AS period_updates FROM history
        ) SELECT id,chain_id,owner_id,owner_name,owner_account,title,detail,status,priority,blocker,due_date,item_date,start_date,
            period_updates,last_progress_date FROM ranked WHERE position=1 AND active=1 AND (status<>'done' OR coalesce(last_progress_date,item_date)>=?3)
            ORDER BY coalesce(nullif(morning_sort_order,0),2147483647),owner_name,owner_id,due_date,id"),
          params![end.to_string(),ctx.org.id,start.to_string()])?;
    for item in &mut list {
        flags(item, end);
    }
    let count = |k: &str| list.iter().filter(|i| i[k] == true).count();
    let completed = list.iter().filter(|i| i["status"] == "done").count();
    let members = list
        .iter()
        .filter_map(|i| integer(&i["owner_id"]))
        .collect::<HashSet<_>>()
        .len();
    Ok(
        json!({"from":start.to_string(),"to":end.to_string(),"organization":ctx.org.selected["path"],"items":list,
        "summary":{"total":list.len(),"completed":completed,"active":list.len()-completed,"risk":count("needs_attention"),
        "overdue":count("is_overdue"),"stale":count("is_stale"),"members":members}}),
    )
}
fn carry(ctx: &Ctx, d: NaiveDate, target: Option<i64>) -> Result<usize> {
    if d < today() {
        return Ok(0);
    }
    ctx.db.execute(&format!("INSERT INTO morning_items(owner_id,item_date,title,detail,status,priority,blocker,due_date,
        root_id,carry_from_id,carried_from_date,updated_by,created_at,updated_at,active)
        SELECT i.owner_id,?3,i.title,coalesce(i.detail,''),i.status,coalesce(nullif(i.priority,''),'normal'),
         coalesce(i.blocker,''),coalesce(nullif(i.due_date,''),?3),coalesce(i.root_id,i.id),i.id,i.item_date,i.updated_by,?4,?4,1
        {ITEMS} WHERE {TEAM} AND u.active=1 AND {ELIGIBLE} AND i.item_date<?3 AND i.active=1 AND i.status<>'done'
        AND NOT EXISTS (SELECT 1 FROM morning_items n WHERE coalesce(n.root_id,n.id)=coalesce(i.root_id,i.id)
            AND n.item_date<=?3 AND (n.item_date>i.item_date OR (n.item_date=i.item_date AND n.id>i.id)))
        ORDER BY i.owner_id,i.id"),params![target,ctx.org.id,d.to_string(),now()]).map_err(Into::into)
}
fn version(ctx: &Ctx, d: NaiveDate, target: Option<i64>) -> Result<String> {
    let stats: String = ctx.db.query_row(
        &format!(
            "SELECT count(*)||':'||coalesce(max(i.updated_at),'')||':'||coalesce(sum(i.version),0)
        {ITEMS} WHERE {TEAM} AND {ELIGIBLE} AND i.active=1 AND i.item_date IN (?3,?4)"
        ),
        params![target, ctx.org.id, d.to_string(), previous(d)],
        |r| r.get(0),
    )?;
    let order:String=ctx.db.query_row(&format!("SELECT coalesce(group_concat(pair,','),'') FROM (
        SELECT u.id||':'||u.morning_sort_order AS pair {USERS} WHERE {TEAM} AND {ELIGIBLE} AND u.active=1
        ORDER BY coalesce(nullif(u.morning_sort_order,0),2147483647),u.display_name,u.id)"),params![target,ctx.org.id],|r|r.get(0))?;
    Ok(format!("{stats}:{order}"))
}
fn board(ctx: &Ctx, d: NaiveDate, target: Option<i64>) -> Result<Value> {
    let db = ctx.db;
    let carried = carry(ctx, d, target)?;
    let prev = previous(d);
    let mut items=rows(db,&format!("WITH progress AS (
        SELECT coalesce(i.root_id,i.id) AS chain,coalesce(max(CASE WHEN {MANUAL} THEN i.item_date END),min(i.item_date)) AS last_progress_date
        {ITEMS} WHERE {TEAM} AND i.active=1 AND i.item_date<=?3 GROUP BY chain)
        SELECT {COLUMNS},u.morning_sort_order AS owner_sort_order,p.last_progress_date {ITEMS} {PERSONAL}
        LEFT JOIN progress p ON p.chain=coalesce(i.root_id,i.id)
        WHERE {TEAM} AND {ELIGIBLE} AND i.active=1 AND (i.item_date=?3 OR
           (i.item_date=?4 AND i.status='done' AND NOT EXISTS (
            SELECT 1 FROM morning_items n WHERE n.active=1 AND coalesce(n.root_id,n.id)=coalesce(i.root_id,i.id)
                AND (n.item_date=?3 OR (n.item_date=?4 AND n.id>i.id)))))
        ORDER BY coalesce(nullif(u.morning_sort_order,0),2147483647),u.display_name,
           CASE i.status WHEN 'risk' THEN 0 WHEN 'doing' THEN 1 WHEN 'todo' THEN 2 ELSE 3 END,i.updated_at DESC"),
        params![target,ctx.org.id,d.to_string(),prev])?;
    let mut retained = 0;
    for i in &mut items {
        let old = i["item_date"] == prev;
        if old {
            i["retained_from_date"] = json!(prev);
            retained += 1;
        }
        i["retained_from_previous_workday"] = json!(old);
        duration(i);
        flags(i, d);
    }
    let users=rows(db,&format!("SELECT u.id,u.username,u.display_name,u.user_type,u.morning_sort_order,coalesce(t.name,u.user_type) AS user_type_name
          {USERS} WHERE {TEAM} AND u.active=1 AND {ELIGIBLE}
          ORDER BY coalesce(nullif(u.morning_sort_order,0),2147483647),t.sort_order,u.display_name,u.id"),params![target,ctx.org.id])?;
    Ok(
        json!({"date":d.to_string(),"today":today().to_string(),"read_only":d<today(),"carried_count":carried,"retained_completed_count":retained,
              "retained_from_date":prev,"items":items,"users":users,"version_token":version(ctx,d,target)?}),
    )
}
fn month(ctx: &Ctx) -> Result<Value> {
    let end = day(ctx.call.q("to"))?;
    let start = match ctx.call.q("from") {
        "" => end.with_day(1).unwrap(),
        s => date(s)?,
    };
    if !(0..31).contains(&(end - start).num_days()) || end > today() {
        return err(400, "请选择截至今天的 1 到 31 天");
    }
    let uid = ctx.dashboard_target()?.unwrap_or(ctx.a.uid()?);
    let mut result = board(ctx, end, ctx.dashboard_target()?)?;
    for (k, key) in [("items", "owner_id"), ("users", "id")] {
        if let Some(v) = result[k].as_array_mut() {
            v.retain(|row| row[key] == uid);
        }
    }
    let mut list=rows(ctx.db,&format!("SELECT i.*,u.display_name AS owner_name,coalesce(root.item_date,i.item_date) AS start_date {ITEMS}
         LEFT JOIN morning_items root ON root.id=coalesce(i.root_id,i.id) WHERE {TEAM} AND {ELIGIBLE} AND i.active=1
         AND i.owner_id=?3 AND i.item_date BETWEEN ?4 AND ?5 ORDER BY i.item_date,i.id"),
         params![ctx.dashboard_target()?,ctx.org.id,uid,start.to_string(),end.to_string()])?;
    if let Some(added) = result["items"].as_array() {
        for row in added {
            if let Some(old) = list.iter_mut().find(|v| id(v) == id(row)) {
                *old = row.clone();
            } else {
                list.push(row.clone());
            }
        }
    }
    Ok(json!({"today":result,"monthItems":list}))
}
fn history(ctx: &Ctx, key: i64) -> Result<Value> {
    let mut item = one(
        ctx.db,
        &format!(
            "SELECT {COLUMNS},u.org_unit_id AS owner_org_unit_id {ITEMS} {PERSONAL}
        WHERE i.active=1 AND i.id=? AND u.org_unit_id=?"
        ),
        [key, ctx.org.id],
    )?
    .ok_or_else(|| Error(404, "早例会事项不存在".into()))?;
    let root = integer(&item["root_id"]).unwrap_or(key);
    let mut history=rows(ctx.db,&format!("SELECT {COLUMNS} {ITEMS} {PERSONAL} WHERE i.active=1 AND u.org_unit_id=? AND coalesce(i.root_id,i.id)=?
                        AND {MANUAL} ORDER BY i.item_date,i.id"),[ctx.org.id,root])?;
    duration(&mut item);
    for row in &mut history {
        duration(row);
    }
    Ok(json!({"item":item,"history":history}))
}
fn sort(ctx: &Ctx) -> Result<Value> {
    ctx.a.admin()?;
    let ids = ctx.body["user_ids"]
        .as_array()
        .ok_or_else(|| Error::bad("早例会排序格式不正确"))?
        .iter()
        .map(|v| integer(v).ok_or_else(|| Error::bad("早例会排序包含无效成员")))
        .collect::<Result<Vec<_>>>()?;
    let users = rows(
        ctx.db,
        &format!("SELECT u.id {USERS} WHERE {ELIGIBLE} AND u.active=1 AND u.org_unit_id=?"),
        [ctx.org.id],
    )?;
    if ids.len() != users.len()
        || ids.iter().copied().collect::<HashSet<_>>() != users.iter().map(id).collect()
    {
        return err(400, "排序名单与当前团队早例会成员不一致，请刷新后重试");
    }
    for (n, key) in ids.iter().enumerate() {
        ctx.db.execute(
            "UPDATE users SET morning_sort_order=? WHERE id=?",
            params![n + 1, key],
        )?;
    }
    ctx.audit().log(
        ctx.db,
        "morning.order",
        "morning_item",
        None,
        "早例会成员顺序已更新",
        json!({"user_ids":ids}),
    )?;
    let mut out = board(ctx, day(text(&ctx.body["date"]))?, None)?;
    out["message"] = json!("早例会顺序已更新");
    Ok(out)
}
fn save(ctx: &Ctx, key: Option<i64>) -> Result<Value> {
    let uid = ctx.a.uid()?;
    let db = ctx.db;
    let b = &ctx.body;
    let admin = ctx.a.user["role"] == "admin";
    let mut row = if let Some(k) = key {
        let old=one(db,"SELECT i.* FROM morning_items i JOIN users u ON u.id=i.owner_id WHERE i.id=? AND u.org_unit_id=? AND i.active=1",[k,ctx.org.id])?
           .ok_or_else(||Error(404,"早例会事项不存在".into()))?;
        if date(text(&old["item_date"]))? < today() {
            return err(400, "已结束日期不能修改");
        }
        if !admin && old["owner_id"] != uid {
            return err(403, "只能更新自己的早例会事项");
        }
        if !b["expected_version"].is_null()
            && integer(&b["expected_version"]) != integer(&old["version"])
        {
            return err(409, "该事项已被其他人更新，请刷新后重试");
        }
        old
    } else {
        json!({"owner_id":uid,"status":"todo","priority":"normal","item_date":today().to_string()})
    };
    let stamp = now();
    if ctx.call.method == "DELETE" {
        let day = date(text(&row["item_date"]))?;
        let chain = integer(&row["root_id"]).unwrap_or_else(|| id(&row));
        let n=db.execute("UPDATE morning_items SET active=0,updated_by=?,updated_at=?,version=version+1
            WHERE active=1 AND item_date>=? AND coalesce(root_id,id)=? AND owner_id IN (SELECT id FROM users WHERE org_unit_id=?)",
            params![uid,stamp,day.to_string(),chain,ctx.org.id])?;
        ctx.audit().log(
            db,
            "morning.delete",
            "morning_item",
            key,
            "早例会事项已删除",
            json!({"item_date":row["item_date"],"chain_id":chain,"affected":n}),
        )?;
        let mut out = board(ctx, day, None)?;
        out["message"] = json!("早例会事项已删除");
        return Ok(out);
    }
    let mut changed = vec![];
    for k in [
        "title",
        "detail",
        "blocker",
        "due_date",
        "item_date",
        "status",
        "priority",
        "owner_id",
    ] {
        if let Some(v) = b.get(k) {
            if k == "owner_id" && !admin && integer(v) != Some(uid) {
                return err(403, "只能登记自己的早例会事项");
            }
            row[k] = v.clone();
            changed.push(k);
        }
    }
    if changed.is_empty() || text(&row["title"]).is_empty() {
        return err(400, "请填写事项内容和标题");
    }
    if !matches!(text(&row["status"]), "todo" | "doing" | "risk" | "done") {
        return err(400, "事项状态不正确");
    }
    if !matches!(text(&row["priority"]), "normal" | "high" | "low") {
        return err(400, "优先级不正确");
    }
    let d = date(text(&row["item_date"]))?;
    if d < today() {
        return err(400, "已结束日期不能修改");
    }
    let due = match text(&row["due_date"]) {
        "" if key.is_none() => d.to_string(),
        "" => String::new(),
        v => date(v)?.to_string(),
    };
    let owner = integer(&row["owner_id"]);
    if count(db,&format!("SELECT count(*) {USERS} WHERE {ELIGIBLE} AND u.active=1 AND u.org_unit_id=? AND u.id=?"),
       params![ctx.org.id,owner])?!=1{return err(400,"该账号未纳入早例会跟踪名单");}
    let (entity, op, msg) = if let Some(k) = key {
        let updated=db.execute("UPDATE morning_items SET owner_id=?,item_date=?,title=?,detail=?,status=?,priority=?,blocker=?,due_date=?,updated_by=?,
           updated_at=?,version=version+1 WHERE id=? AND version=?",params![owner,d.to_string(),text(&row["title"]),text(&row["detail"]),
           text(&row["status"]),text(&row["priority"]),text(&row["blocker"]),due,uid,stamp,k,integer(&row["version"])])?;
        if updated != 1 {
            return err(409, "该事项已被其他人更新，请刷新后重试");
        }
        (k, "morning.update", "早例会事项已更新")
    } else {
        db.execute("INSERT INTO morning_items(owner_id,item_date,title,detail,status,priority,blocker,due_date,updated_by,created_at,updated_at,active)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,1)",params![owner,d.to_string(),text(&row["title"]),text(&row["detail"]),text(&row["status"]),
           text(&row["priority"]),text(&row["blocker"]),due,uid,stamp,stamp])?;
        let k = db.last_insert_rowid();
        db.execute("UPDATE morning_items SET root_id=id WHERE id=?", [k])?;
        (k, "morning.create", "早例会事项已创建")
    };
    ctx.audit().log(
        db,
        op,
        "morning_item",
        entity,
        msg,
        json!({"fields":changed,"owner_id":owner,"item_date":d.to_string()}),
    )?;
    let mut out = board(ctx, d, None)?;
    out["message"] = json!(msg);
    Ok(out)
}
pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    let key = |raw: &str| {
        raw.parse::<i64>()
            .map_err(|_| Error::bad("早例会事项编号无效"))
    };
    match (ctx.call.method.as_str(), parts) {
        ("GET", [_]) => board(ctx, day(ctx.call.q("date"))?, ctx.dashboard_target()?),
        ("GET", [_, "month"]) => month(ctx),
        ("GET", [_, "report"]) => report(ctx),
        ("GET", [_, "version"]) => {
            let d = day(ctx.call.q("date"))?;
            Ok(json!({"date":d.to_string(),"version_token":version(ctx,d,None)?}))
        }
        ("GET", [_, k, "history"]) => history(ctx, key(k)?),
        ("PATCH", [_, "order"]) => sort(ctx),
        ("POST", [_]) => save(ctx, None),
        ("PATCH" | "DELETE", [_, k]) => save(ctx, Some(key(k)?)),
        _ => err(404, "早例会接口不存在"),
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn weekends_are_excluded() {
        let friday = date("2026-08-14").unwrap();
        let monday = date("2026-08-17").unwrap();
        assert_eq!(previous(monday), friday.to_string());
        assert_eq!(workdays(friday, monday), 1);
        assert_eq!(workdays(friday, friday + Days::new(2)), 0);
        assert_eq!(workdays(friday, friday + Days::new(14)), 10);
    }
}
