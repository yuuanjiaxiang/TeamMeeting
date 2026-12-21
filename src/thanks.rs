//! Thank You votes. Rankings count direct receivers. Candidate lists include
//! accessible descendants and votes from sibling organizations stay private.
pub mod insights;
use crate::{api::Ctx, db::*, err, Error, Result};
use chrono::{Datelike, Days};
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::HashSet;

const VOTES:&str="FROM thank_you_votes v JOIN users giver ON giver.id=v.voter_id JOIN users receiver ON receiver.id=v.receiver_id
    LEFT JOIN org_units giver_org ON giver_org.id=giver.org_unit_id LEFT JOIN org_units receiver_org ON receiver_org.id=receiver.org_unit_id
    WHERE giver.org_unit_id IN (SELECT value FROM json_each(?1)) AND receiver.org_unit_id IN (SELECT value FROM json_each(?2))";
fn votes(ctx: &Ctx, from: &str, to: &str) -> Result<Vec<Value>> {
    let mut list=rows(ctx.db,&format!("SELECT v.*,giver.display_name AS voter_name,receiver.display_name AS receiver_name,
         giver.org_unit_id AS voter_org_unit_id,giver_org.name AS voter_org_name,receiver.org_unit_id AS receiver_org_unit_id,
         receiver_org.name AS receiver_org_name {VOTES} AND (?3='' OR v.week_start>=?3) AND (?4='' OR v.week_start<=?4)
         ORDER BY v.week_start DESC,v.created_at DESC"),params![json!(ctx.org.ancestors),json!(ctx.org.descendants),from,to])?;
    for v in &mut list {
        v["cross_team"] = json!(v["voter_org_unit_id"] != v["receiver_org_unit_id"]);
    }
    Ok(list)
}
fn dashboard(ctx: &Ctx) -> Result<Value> {
    let target = ctx.dashboard_target()?;
    let c = ctx.call;
    let db = ctx.db;
    let ancestors = json!(ctx.org.ancestors);
    let filter="FROM thank_you_votes v JOIN users receiver ON receiver.id=v.receiver_id
        JOIN users giver ON giver.id=v.voter_id LEFT JOIN user_types t ON t.key=receiver.user_type
        WHERE (?1='' OR v.week_start>=?1) AND (?2='' OR v.week_start<=?2)
          AND receiver.active=1 AND coalesce(t.include_in_thanks,1)=1 AND
          ((?3 IS NULL AND receiver.org_unit_id=?4 AND giver.org_unit_id IN (SELECT value FROM json_each(?5))) OR receiver.id=?3)";
    let args = params![c.q("from"), c.q("to"), target, ctx.org.id, ancestors];
    let stars = rows(
        db,
        &format!(
            "SELECT receiver.id,receiver.display_name,count(*) AS thanks {filter}
        GROUP BY receiver.id ORDER BY thanks DESC,receiver.display_name"
        ),
        args,
    )?;
    let weekly=rows(db,&format!("SELECT v.week_start,count(*) AS thanks {filter} GROUP BY v.week_start ORDER BY v.week_start"),args)?;
    let details = if c.q("include_details") == "1" && !ctx.a.user.is_null() {
        rows(db,&format!("SELECT v.id,v.receiver_id,v.week_start,v.evidence,v.created_at,giver.display_name AS giver_name
            {filter} AND receiver.id=?6 ORDER BY v.week_start DESC,v.created_at DESC,v.id DESC"),
            params![c.q("from"),c.q("to"),target,ctx.org.id,ancestors,target.unwrap_or(ctx.a.uid()?)])?
    } else {
        vec![]
    };
    Ok(json!({"stars":stars,"weekly":weekly,"details":details}))
}
fn evidence(b: &Value) -> Result<&str> {
    let evidence = text(&b["evidence"]);
    if evidence.chars().count() < 5 {
        return err(400, "请写下具体事实依据");
    }
    Ok(evidence)
}
fn send(ctx: &Ctx) -> Result<Value> {
    let db = ctx.db;
    let uid = ctx.a.uid()?;
    let b = &ctx.body;
    let raw = if b["receiver_ids"].is_null() {
        &b["receiver_id"]
    } else {
        &b["receiver_ids"]
    };
    let mut seen = HashSet::new();
    let ids: Vec<i64> = raw
        .as_array()
        .map_or_else(|| std::slice::from_ref(raw), Vec::as_slice)
        .iter()
        .filter_map(integer)
        .filter(|n| seen.insert(*n))
        .collect();
    if ids.is_empty() {
        return err(400, "请选择感谢对象");
    }
    if ids.contains(&uid) {
        return err(400, "不能给自己点赞");
    }
    let day = match text(&b["week_start"]) {
        "" => today(),
        s => date(s)?,
    };
    let monday = (day - Days::new(day.weekday().num_days_from_monday().into())).to_string();
    let note = evidence(b)?;
    if !ctx
        .org
        .ancestors
        .contains(&integer(&ctx.a.user["org_unit_id"]).unwrap_or(0))
    {
        return err(403, "只能在本人所属团队或其下级团队范围送出感谢");
    }
    let max = limit(db, "thank_you_weekly_limit", 3, 1, 20)?;
    let left = (max
        - count(
            db,
            "SELECT count(*) FROM thank_you_votes WHERE voter_id=? AND week_start=?",
            params![uid, monday],
        )?)
    .max(0);
    if ids.len() > left as usize {
        return err(
            400,
            format!("本周最多点赞 {max} 人，当前还可感谢 {left} 人"),
        );
    }
    if count(db,"SELECT count(*) FROM users u LEFT JOIN user_types t ON t.key=u.user_type WHERE u.active=1 AND coalesce(t.include_in_thanks,1)=1
        AND u.id IN (SELECT value FROM json_each(?)) AND u.org_unit_id IN (SELECT value FROM json_each(?))",
        params![json!(ids),json!(ctx.org.descendants)])?!=ids.len() as i64{
        return err(400,"感谢对象不存在、已停用或不在当前团队及下级团队");
    }
    let existing=rows(db,"SELECT u.display_name FROM thank_you_votes v JOIN users u ON u.id=v.receiver_id WHERE v.voter_id=? AND v.week_start=?
        AND v.receiver_id IN (SELECT value FROM json_each(?))",params![uid,monday,json!(ids)])?;
    if !existing.is_empty() {
        let names = existing
            .iter()
            .map(|v| text(&v["display_name"]))
            .collect::<Vec<_>>()
            .join("、");
        return err(400, format!("本周已经感谢过：{names}"));
    }
    let stamp = now();
    for receiver in &ids {
        db.execute("INSERT INTO thank_you_votes(voter_id,receiver_id,week_start,evidence,created_at) VALUES(?,?,?,?,?)",
          params![uid,receiver,monday,note,stamp])?;
    }
    ctx.audit().log(
        db,
        "thank_you.create",
        "thank_you",
        None,
        "Thank You 已送达",
        json!({"receiver_ids":ids,"week_start":monday}),
    )?;
    Ok(json!({"message":"Thank You 已送达","votes":votes(ctx,&monday,&monday)?}))
}
pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    if parts == ["thank-you", "insights"] {
        return insights::get(ctx);
    }
    if parts[0] == "dashboards" {
        return dashboard(ctx);
    }
    let db = ctx.db;
    match ctx.call.method.as_str() {
        "GET" => Ok(
            json!({"votes":votes(ctx,ctx.call.q("from"),ctx.call.q("to"))?,"users":ctx.org.users(db,"thanks")?}),
        ),
        "POST" => send(ctx),
        method => {
            let key = parts[1]
                .parse::<i64>()
                .map_err(|_| Error::bad("感谢编号无效"))?;
            let row=one(db,&format!("SELECT v.voter_id,v.receiver_id,v.week_start,v.created_at,giver.display_name AS voter_name,
                receiver.display_name AS receiver_name {VOTES} AND v.id=?3"),params![json!(ctx.org.ancestors),json!(ctx.org.descendants),key])?
                .ok_or_else(||Error(404,"感谢记录不存在".into()))?;
            if ctx.a.user["role"] != "admin"
                && (row["voter_id"] != ctx.a.uid()?
                    || !text(&row["created_at"]).starts_with(&today().to_string()))
            {
                return err(403, "仅可编辑或删除当天自己送出的感谢");
            }
            if method == "PATCH" {
                db.execute(
                    "UPDATE thank_you_votes SET evidence=? WHERE id=?",
                    params![evidence(&ctx.body)?, key],
                )?;
                ctx.audit().log(
                    db,
                    "thank_you.update",
                    "thank_you",
                    key,
                    "Thank You 记录已更新",
                    json!({"week_start":row["week_start"]}),
                )?;
                Ok(json!({"message":"感谢记录已更新"}))
            } else {
                db.execute("DELETE FROM thank_you_votes WHERE id=?", [key])?;
                ctx.audit().log(
                    db,
                    "thank_you.delete",
                    "thank_you",
                    key,
                    "Thank You 记录已删除",
                    row,
                )?;
                Ok(json!({"message":"感谢记录已删除"}))
            }
        }
    }
}
