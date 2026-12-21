//! Apply source permissions before counting or limiting results.
use crate::{api::Ctx, db::*, err, Error, Result};
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::BTreeMap;
const ARCHIVE: &str = include_str!("../team_loop/archive.sql");

pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    let mut allowed = Vec::new();
    for module in ["meetings", "members", "moments", "morning"] {
        match ctx.a.require(ctx.db, module, "GET") {
            Ok(()) => allowed.push(module),
            Err(Error(403, _)) => (),
            Err(e) => return Err(e),
        }
    }
    let visible = json!(ctx.org.visible);
    let ancestors = json!(ctx.org.ancestors);
    let allowed = json!(allowed);
    if parts[1] == "years" {
        let query = format!(
            "{ARCHIVE} SELECT substr(date,1,4) AS year,type,type_label,count(*) AS n FROM archive
            WHERE date GLOB '[0-9][0-9][0-9][0-9]*' GROUP BY year,type"
        );
        let mut years = BTreeMap::new();
        for row in rows(
            ctx.db,
            &query,
            params![visible, ancestors, ctx.org.id, allowed, "all"],
        )? {
            let year = text(&row["year"]).to_string();
            let entry = years
                .entry(year.clone())
                .or_insert_with(|| json!({"year":year,"total":0,"types":{}}));
            entry["total"] =
                json!(integer(&entry["total"]).unwrap_or(0) + integer(&row["n"]).unwrap_or(0));
            entry["types"][text(&row["type"])] =
                json!({"label":row["type_label"],"count":row["n"]});
        }
        return Ok(json!({"years":years.into_values().rev().collect::<Vec<_>>()}));
    }
    let c = ctx.call;
    let year = c.q("year").trim();
    let keyword = c.q("keyword").trim();
    if !year.is_empty() && (year.len() != 4 || !year.bytes().all(|n| n.is_ascii_digit())) {
        return err(400, "年份格式不正确");
    }
    if keyword.chars().count() > 80 {
        return err(400, "搜索关键词最多 80 个字符");
    }
    let kind = match c.q("type").trim() {
        t @ ("meetings" | "meeting_items" | "team_posts" | "team_replies" | "moments"
        | "morning") => t,
        _ => "all",
    };
    let limit = c.q("limit").parse::<i64>().unwrap_or(40).clamp(10, 80);
    let query=format!("{ARCHIVE} SELECT type,type_label,id,title,substr(body,1,500) AS body,date,owner,module FROM archive
        WHERE (?6='' OR substr(date,1,4)=?6) AND (?7='' OR instr(lower(title||' '||body||' '||owner),lower(?7))>0)
        ORDER BY date DESC,id DESC LIMIT ?8");
    let results = rows(
        ctx.db,
        &query,
        params![visible, ancestors, ctx.org.id, allowed, kind, year, keyword, limit],
    )?;
    Ok(json!({"results":results,"keyword":keyword,"year":year,"type":kind}))
}
