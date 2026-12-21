//! Red/black scoring and dashboard. Detail and point visibility are independent.
use crate::{api::Ctx, db::*, err, org::id, Error, Result};
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::HashMap;

fn rules(ctx: &Ctx) -> Result<Value> {
    let db = ctx.db;
    let mut out = json!({});
    let kind = if ctx.call.method == "POST" {
        let uid = ctx.a.admin()?;
        let content = text(&ctx.body["content"]);
        if content.is_empty() {
            return err(400, "规则内容不能为空");
        }
        let title = match text(&ctx.body["title"]) {
            "" => content.chars().take(24).collect::<String>(),
            v => v.into(),
        };
        let kind = if ctx.body["kind"] == "black" {
            "black"
        } else {
            "red"
        };
        db.execute("INSERT INTO red_black_rules(title,kind,content,active,created_by,created_at) VALUES(?,?,?,1,?,?)",params![title,kind,content,uid,now()])?;
        ctx.audit().log(
            db,
            "rule.create",
            "red_black_rule",
            db.last_insert_rowid(),
            "红黑榜规则已发布",
            json!({"kind":kind}),
        )?;
        out["message"] = json!("规则已发布");
        ""
    } else {
        ctx.call.q("kind")
    };
    out["rules"] = json!(rows(
        db,
        "SELECT * FROM red_black_rules WHERE ?1='' OR kind=?1 ORDER BY created_at DESC",
        [kind]
    )?);
    Ok(out)
}
fn save(ctx: &Ctx, key: Option<i64>) -> Result<&'static str> {
    let uid = ctx.a.admin()?;
    let db = ctx.db;
    let b = &ctx.body;
    let day = today().to_string();
    let stamp = match text(&b["score_date"]) {
        "" => day.clone(),
        s => date(s)?.to_string(),
    };
    let old = if let Some(k) = key {
        let row=one(db,"SELECT s.* FROM red_black_scores s JOIN users u ON u.id=s.user_id WHERE s.id=? AND u.org_unit_id=?",[k,ctx.org.id])?
            .ok_or_else(||Error(404,"积分记录不存在".into()))?;
        if row["score_date"] != day || stamp != day {
            return err(400, "仅允许编辑当天积分明细，积分日期只能保持当天");
        }
        row
    } else {
        Value::Null
    };
    let user = integer(&b["user_id"]).or_else(|| integer(&old["user_id"]));
    if count(db,"SELECT count(*) FROM users u LEFT JOIN user_types t ON t.key=u.user_type WHERE u.active=1 AND u.org_unit_id=?
       AND u.id=? AND coalesce(t.include_in_rules,1)=1",params![ctx.org.id,user])?==0{
        return err(400,"该账号未纳入红黑榜名单");
    }
    let rule = integer(&b["rule_id"]).filter(|n| *n != 0);
    let kind = if let Some(r) = rule {
        one(
            db,
            "SELECT kind FROM red_black_rules WHERE id=? AND active=1",
            [r],
        )?
        .ok_or_else(|| Error(404, "规则不存在".into()))?["kind"]
            .clone()
    } else {
        b.get("kind").unwrap_or(&old["kind"]).clone()
    };
    if kind != "black" && kind != "red" {
        return err(400, "积分类型不正确");
    }
    let mut points = integer(&b["points"])
        .or_else(|| integer(&old["points"]))
        .unwrap_or(0)
        .checked_abs()
        .ok_or_else(|| Error::bad("积分不正确"))?;
    if kind == "black" {
        points = -points;
    }
    let reason = text(&b["reason"]);
    let (op, msg, entity) = if let Some(k) = key {
        db.execute("UPDATE red_black_scores SET user_id=?,rule_id=?,kind=?,points=?,reason=?,score_date=? WHERE id=?",
        params![user,rule,text(&kind),points,reason,stamp,k])?;
        ("score.update", "积分已更新", k)
    } else {
        db.execute("INSERT INTO red_black_scores(user_id,rule_id,kind,points,reason,score_date,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)",
        params![user,rule,text(&kind),points,reason,stamp,uid,now()])?;
        ("score.create", "积分已记录", db.last_insert_rowid())
    };
    ctx.audit().log(
        db,
        op,
        "red_black_score",
        entity,
        msg,
        json!({"user_id":user,"points":points}),
    )?;
    Ok(msg)
}
const PERIOD: &str = "(?1='' OR s.score_date>=?1) AND (?2='' OR s.score_date<=?2)";
const SCOPE: &str = "((?3 IS NULL AND u.org_unit_id=?4) OR u.id=?3)";
const ELIGIBLE: &str = "u.active=1 AND coalesce(t.include_in_rules,1)=1";
const AMOUNTS:&str="sum(CASE WHEN s.kind='red' THEN abs(s.points) ELSE 0 END) AS red_points,
                    sum(CASE WHEN s.kind='black' AND ?5 THEN abs(s.points) ELSE 0 END) AS black_points";
fn dashboard(ctx: &Ctx, points: bool, details: bool) -> Result<Value> {
    let db = ctx.db;
    let c = ctx.call;
    let target = ctx.dashboard_target()?;
    let args = params![c.q("from"), c.q("to"), target, ctx.org.id, points];
    let totals=rows(db,&format!("SELECT u.id,u.display_name,{AMOUNTS} FROM users u LEFT JOIN user_types t ON t.key=u.user_type
       LEFT JOIN red_black_scores s ON s.user_id=u.id AND {PERIOD} WHERE {ELIGIBLE} AND {SCOPE} GROUP BY u.id
       ORDER BY red_points DESC,black_points,u.display_name"),args)?;
    let scores = format!(
        "FROM red_black_scores s JOIN users u ON u.id=s.user_id WHERE {PERIOD} AND {SCOPE}"
    );
    let timeline = rows(
        db,
        &format!(
            "SELECT s.score_date,{AMOUNTS} {scores} GROUP BY s.score_date ORDER BY s.score_date"
        ),
        args,
    )?;
    let monthly = rows(
        db,
        &format!(
            "SELECT s.user_id,CAST(strftime('%m',s.score_date) AS INTEGER) AS month,{AMOUNTS}
         {scores} GROUP BY s.user_id,month"
        ),
        args,
    )?;
    let mut months = HashMap::new();
    for m in monthly {
        months.insert(
            (
                integer(&m["user_id"]).unwrap_or(0),
                integer(&m["month"]).unwrap_or(0),
            ),
            json!({"red":m["red_points"],"black":m["black_points"]}),
        );
    }
    let mut annual = vec![];
    for u in &totals {
        let mut row = json!({"id":u["id"],"display_name":u["display_name"],"months":{},"total_red":u["red_points"],"total_black":u["black_points"]});
        for month in 1..=12 {
            row["months"][month.to_string()] = months
                .remove(&(id(u), month))
                .unwrap_or_else(|| json!({"red":0,"black":0}));
        }
        annual.push(row);
    }
    let entries = if c.q("include_details") == "1" && !ctx.a.user.is_null() {
        rows(db,&format!("SELECT s.id,s.user_id,s.score_date,s.kind,CASE WHEN s.kind='red' OR ?5 THEN s.points END AS points,s.reason AS evidence,
           r.title AS rule_title FROM red_black_scores s JOIN users u ON u.id=s.user_id LEFT JOIN user_types t ON t.key=u.user_type
           LEFT JOIN red_black_rules r ON r.id=s.rule_id WHERE {PERIOD} AND {SCOPE} AND {ELIGIBLE} AND s.user_id=?6 AND (s.kind='red' OR ?7)
           ORDER BY s.score_date DESC,s.created_at DESC,s.id DESC"),params![c.q("from"),c.q("to"),target,ctx.org.id,points,target.unwrap_or(ctx.a.uid()?),details])?
    } else {
        vec![]
    };
    Ok(
        json!({"totals":totals,"timeline":timeline,"annual":annual,"details":entries,"show_black_points":points,"show_black_details":details}),
    )
}
pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    if parts[0] == "rules" {
        return rules(ctx);
    }
    let db = ctx.db;
    let admin = ctx.a.admin().is_ok();
    let points = admin || setting(db, "red_black_show_black_points", "1")? == "1";
    let details = admin || setting(db, "red_black_show_black_details", "1")? == "1";
    if parts[0] == "dashboards" {
        return dashboard(ctx, points, details);
    }
    let mut out = json!({});
    let day = today().to_string();
    let (from, to, user) = if ctx.call.method == "GET" {
        let user = ctx
            .call
            .query
            .get("user_id")
            .map(|s| s.parse::<i64>().map_err(|_| Error::bad("成员参数不正确")))
            .transpose()?;
        (ctx.call.q("from"), ctx.call.q("to"), user)
    } else {
        let key = parts
            .get(1)
            .map(|s| s.parse::<i64>().map_err(|_| Error::bad("积分编号无效")))
            .transpose()?;
        out["message"] = json!(save(ctx, key)?);
        if key.is_some() {
            (day.as_str(), day.as_str(), None)
        } else {
            ("", "", None)
        }
    };
    let mut list=rows(db,&format!("SELECT s.*,u.display_name,r.title AS rule_title FROM red_black_scores s JOIN users u ON u.id=s.user_id
        LEFT JOIN red_black_rules r ON r.id=s.rule_id WHERE {PERIOD} AND u.org_unit_id=?3 AND (?4 IS NULL OR s.user_id=?4)
          AND (s.kind='red' OR ?5) ORDER BY s.score_date DESC,s.created_at DESC"),params![from,to,ctx.org.id,user,details])?;
    if !points {
        for score in &mut list {
            if score["kind"] == "black" {
                score["points"] = Value::Null;
            }
        }
    }
    out["scores"] = Value::Array(list);
    Ok(out)
}
