//! TOP3 analysis is local. A word contributes at most one count per vote.
use super::*;
use chrono::{Months, NaiveDate, Utc};
use regex::Regex;
use ring::digest::{Context, SHA256};
use rusqlite::{Connection, TransactionBehavior};
use std::{
    collections::{BTreeMap, BTreeSet, HashMap},
    sync::LazyLock,
};

const KEYWORDS: &str = include_str!("../../team_loop/thanks_keywords.txt");
static SCRIPT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?is)<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>").unwrap()
});
static TAG: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"<[^>]*>").unwrap());
static CLAUSES: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"[，。！？；、\s,.!?;:：]|感谢|谢谢|非常|特别|以及|并且|能够|帮忙|帮助|我们|大家|你的|您的|他的|她的|为我|给予").unwrap()
});
static LATIN: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\b[a-z][a-z0-9_+#.-]{1,23}\b").unwrap());

fn words(votes: &[Value]) -> Vec<Value> {
    let mut counts = HashMap::<String, usize>::new();
    for v in votes {
        let content = SCRIPT.replace_all(text(&v["evidence"]), " ");
        let content = TAG.replace_all(&content, " ");
        let content = html_escape::decode_html_entities(&content).to_lowercase();
        let mut found: HashSet<_> = KEYWORDS
            .split_whitespace()
            .filter(|w| content.contains(w))
            .collect();
        for clause in CLAUSES.split(&content) {
            if (2..=8).contains(&clause.chars().count())
                && clause
                    .chars()
                    .all(|c| ('\u{4e00}'..='\u{9fff}').contains(&c))
                && !matches!(
                    clause,
                    "感谢" | "谢谢" | "辛苦了" | "小伙伴" | "同事" | "本周" | "这次"
                )
            {
                found.insert(clause);
            }
        }
        for word in LATIN.find_iter(&content).map(|m| m.as_str()) {
            if !matches!(
                word,
                "thanks" | "thank" | "you" | "http" | "https" | "www" | "com"
            ) {
                found.insert(word);
            }
        }
        for word in found {
            *counts.entry(word.to_owned()).or_default() += 1;
        }
    }
    let mut freq = counts.into_iter().collect::<Vec<_>>();
    freq.sort_unstable_by(|(a, n), (b, m)| {
        m.cmp(n)
            .then_with(|| b.chars().count().cmp(&a.chars().count()))
            .then_with(|| a.cmp(b))
    });
    freq.into_iter()
        .take(60)
        .map(|(word, count)| json!({"text":word,"count":count}))
        .collect()
}

// Match the original sorted, UTF-8 Python JSON representation so an existing
// cache can be consumed after an upgrade, and after switching back to Python.
fn fingerprint(votes: &[Value]) -> String {
    let mut h = Context::new(&SHA256);
    h.update(b"dense-cloud-v2[");
    for (i, v) in votes.iter().enumerate() {
        if i > 0 {
            h.update(b", ")
        }
        let row = format!(
            r#"{{"display_name": {}, "evidence": {}, "id": {}, "receiver_id": {}, "week_start": {}}}"#,
            v["display_name"], v["evidence"], v["id"], v["receiver_id"], v["week_start"]
        );
        h.update(row.as_bytes());
    }
    h.update(b"]");
    hex::encode(h.finish())
}

fn analyze(votes: &[Value], start: &str, end: &str, rank: usize) -> Value {
    let cloud = words(votes);
    let topics = cloud
        .iter()
        .take(3)
        .map(|v| text(&v["text"]))
        .collect::<Vec<_>>()
        .join("、");
    let n = votes.len();
    let summary = if topics.is_empty() {
        format!("收到 {n} 次感谢，具体内容见原始感谢记录。")
    } else {
        format!("收到 {n} 次感谢，感谢内容主要涉及{topics}。")
    };
    let examples = votes[n.saturating_sub(3)..]
        .iter()
        .map(|v| text(&v["evidence"]).chars().take(240).collect::<String>())
        .collect::<Vec<_>>();
    json!({"receiver_id":votes[0]["receiver_id"],"display_name":votes[0]["display_name"],"rank":rank,"thanks":n,
        "period_from":start,"period_to":end,"words":cloud,"summary":summary,"examples":examples,
        "generated_at":Utc::now().to_rfc3339(),"method":"根据原始感谢内容提炼关键词，字号按提及的感谢记录数变化。"})
}

fn reports(db: &Connection, org: i64, start: &str, end: &str, persist: bool) -> Result<Vec<Value>> {
    let source=rows(db,"WITH RECURSIVE ancestors(id) AS (
        SELECT id FROM org_units WHERE id=?1 AND active=1
        UNION SELECT p.id FROM org_units o JOIN ancestors a ON o.id=a.id JOIN org_units p ON p.id=o.parent_id WHERE p.active=1
    ) SELECT v.id,v.receiver_id,v.evidence,v.week_start,r.display_name FROM thank_you_votes v
        JOIN users r ON r.id=v.receiver_id JOIN users g ON g.id=v.voter_id LEFT JOIN user_types t ON t.key=r.user_type
        WHERE v.week_start BETWEEN ?2 AND ?3 AND r.org_unit_id=?1 AND r.active=1 AND coalesce(t.include_in_thanks,1)=1
        AND g.org_unit_id IN ancestors ORDER BY v.id",params![org,start,end])?;
    let mut groups = BTreeMap::<i64, Vec<Value>>::new();
    for row in source {
        groups
            .entry(integer(&row["receiver_id"]).ok_or_else(Error::internal)?)
            .or_default()
            .push(row);
    }
    let mut groups = groups.into_iter().collect::<Vec<_>>();
    groups.sort_by(|(a, m), (b, n)| {
        n.len()
            .cmp(&m.len())
            .then_with(|| text(&m[0]["display_name"]).cmp(text(&n[0]["display_name"])))
            .then_with(|| a.cmp(b))
    });
    if persist {
        db.execute(
            "DELETE FROM thank_you_insights WHERE org_unit_id=? AND period_from=? AND period_to=?",
            params![org, start, end],
        )?;
    }
    let mut output = Vec::new();
    for (i, (user, votes)) in groups.into_iter().take(3).enumerate() {
        let key = fingerprint(&votes);
        let cached = if persist {
            None
        } else {
            one(db,"SELECT report_json FROM thank_you_insights WHERE org_unit_id=? AND period_from=? AND period_to=? AND receiver_id=? AND fingerprint=?",
                params![org,start,end,user,key])?.map(|v|parse(&v["report_json"])).filter(|r|r["receiver_id"]==user && r["words"].is_array())
        };
        let mut report = cached.unwrap_or_else(|| analyze(&votes, start, end, i + 1));
        report["rank"] = json!(i + 1);
        if persist {
            db.execute("INSERT INTO thank_you_insights(org_unit_id,period_from,period_to,receiver_id,fingerprint,report_json,generated_at)
                VALUES(?,?,?,?,?,?,?)",params![org,start,end,user,key,report.to_string(),text(&report["generated_at"])])?;
        }
        output.push(report);
    }
    Ok(output)
}

pub fn get(ctx: &Ctx) -> Result<Value> {
    let c = ctx.call;
    let start = match c.q("from") {
        "" => today().with_day(1).unwrap(),
        s => date(s)?,
    };
    let end = match c.q("to") {
        "" => today(),
        s => date(s)?,
    };
    if !(0..=366).contains(&(end - start).num_days()) {
        return err(400, "感谢分析请选择一年以内的有效日期范围");
    }
    let receiver = match c.q("receiver_id") {
        "" => 0,
        s => s
            .parse::<i64>()
            .map_err(|_| Error::bad("感谢分析成员不正确"))?,
    };
    let mut result = reports(
        ctx.db,
        ctx.org.id,
        &start.to_string(),
        &end.to_string(),
        false,
    )?;
    if receiver != 0 {
        result.retain(|v| v["receiver_id"] == receiver);
        if result.is_empty() {
            return err(404, "该成员不在当前团队所选时间的 Thank You TOP3 中");
        }
    }
    Ok(json!({"reports":result}))
}

/// One transaction per period keeps the weekly refresh from blocking other
/// teams for the entire job. Recompute previously cached periods after edits.
pub fn refresh(db: &mut Connection, day: NaiveDate) -> Result<usize> {
    let mut periods = BTreeSet::new();
    for row in rows(db,"SELECT DISTINCT r.org_unit_id AS org,substr(v.week_start,1,7) AS month FROM thank_you_votes v
        JOIN users r ON r.id=v.receiver_id JOIN org_units o ON o.id=r.org_unit_id WHERE o.active=1
        UNION SELECT id,? FROM org_units WHERE active=1",[day.format("%Y-%m").to_string()])? {
        let org=integer(&row["org"]).ok_or_else(Error::internal)?;
        let Ok(start)=date(&format!("{}-01",text(&row["month"]))) else{continue};
        periods.insert((org,start.to_string(),(start+Months::new(1)-Days::new(1)).to_string()));
        periods.insert((org,start.format("%Y-01-01").to_string(),start.format("%Y-12-31").to_string()));
    }
    for row in rows(
        db,
        "SELECT DISTINCT org_unit_id,period_from,period_to FROM thank_you_insights",
        [],
    )? {
        periods.insert((
            integer(&row["org_unit_id"]).ok_or_else(Error::internal)?,
            text(&row["period_from"]).to_owned(),
            text(&row["period_to"]).to_owned(),
        ));
    }
    let mut n = 0;
    for (org, from, to) in periods {
        let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
        n += reports(&tx, org, &from, &to, true)?.len();
        tx.commit()?;
    }
    Ok(n)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn count_distinct_votes_and_ignore_markup() {
        let cloud = words(&[
            json!({"evidence":"感谢技术支持，支持，<script>bad()</script>质量改进 &amp; SQL"}),
            json!({"evidence":"感谢现场支持"}),
        ]);
        assert!(cloud.iter().any(|v| v["text"] == "支持" && v["count"] == 2));
        assert!(cloud.iter().any(|v| v["text"] == "sql"));
        assert!(!cloud
            .iter()
            .any(|v| matches!(text(&v["text"]), "bad" | "amp")));
    }
}
