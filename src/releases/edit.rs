//! Explicit edits can clear dates. Spreadsheet blanks remain the importer's concern.
use super::*;
use crate::org::id;
use chrono::{Datelike, NaiveDate, NaiveDateTime, TimeDelta};

fn selected(ctx: &Ctx, table: &str, key: &Value) -> Result<Value> {
    let key = key
        .as_i64()
        .filter(|n| *n > 0)
        .ok_or_else(|| Error::bad("请选择有效的记录"))?;
    one(
        ctx.db,
        &format!("SELECT * FROM rel_{table} WHERE org=? AND id=?"),
        [ctx.org.id, key],
    )?
    .ok_or_else(|| Error(404, "找不到所选记录".into()))
}
fn field<'a>(b: &'a Value, old: &'a Value, key: &str, required: bool) -> Result<&'a str> {
    let v = b.get(key).unwrap_or(&old[key]);
    let s = text(v);
    let max = if key == "title" { 1024 } else { 160 };
    if (!v.is_string() && (b.get(key).is_some() || !v.is_null()))
        || (required && s.is_empty())
        || s.chars().count() > max
    {
        return err(400, "字段内容为空或超出长度限制");
    }
    Ok(s)
}
fn stamp(v: &Value) -> Result<Option<String>> {
    if v.is_null() || v == "" {
        return Ok(None);
    }
    let s = text(v).replace('/', "-").replace('T', " ");
    let number = s.split('.').next().unwrap_or_default();
    let result = if number.len() == 5 && number.bytes().all(|ch| ch.is_ascii_digit()) {
        let base = NaiveDate::from_ymd_opt(1899, 12, 30)
            .unwrap()
            .and_hms_opt(0, 0, 0)
            .unwrap();
        s.parse::<f64>()
            .ok()
            .filter(|n| *n < 100000.)
            .and_then(|n| {
                base.checked_add_signed(TimeDelta::seconds((n * 86400.).round_ties_even() as i64))
            })
    } else if s.len() == 10 {
        date(&s).ok().and_then(|d| d.and_hms_opt(0, 0, 0))
    } else {
        ["%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S%.f"]
            .iter()
            .find_map(|fmt| NaiveDateTime::parse_from_str(&s, fmt).ok())
    };
    result
        .filter(|v| (1900..=9999).contains(&v.year()))
        .map(|t| Some(t.format("%Y-%m-%d %H:%M").to_string()))
        .ok_or_else(|| Error::bad("时间格式应为 YYYY-MM-DD HH:MM"))
}
fn node(ctx: &Ctx) -> Result<Value> {
    let (db, org, b) = (ctx.db, ctx.org.id, &ctx.body);
    let old = selected(ctx, "node", &b["id"])?;
    let key = id(&old);
    let version = field(b, &old, "version", true)?;
    if old["version"]!=version && (version.contains(" / ") || count(db,"SELECT count(*) FROM rel_node WHERE org=?1 AND trunk=?2 AND (version=?3 OR code=?3) AND id<>?4",
        params![org,text(&old["trunk"]),version,key])?>0){return err(400,"版本号含分隔符或与同一主干的其他版本冲突")}
    let status = field(b, &old, "status", false)?;
    let time = |k: &str| stamp(b.get(k).unwrap_or(&old[k]));
    let (test, tested, packed, pack) = (
        time("test_plan")?,
        time("tested")?,
        time("packed")?,
        time("pack_plan")?,
    );
    let first = test
        .as_ref()
        .or(tested.as_ref())
        .or(packed.as_ref())
        .or(pack.as_ref())
        .ok_or_else(|| Error::bad("至少保留一个转测或出包时间"))?;
    if packed.is_none()
        && count(
            db,
            "SELECT count(*) FROM rel_route WHERE org=? AND target=? AND confirmed=1",
            [org, key],
        )? > 0
    {
        return err(400, "已有确认随包的特性，不能清空实际出包时间");
    }
    db.execute("UPDATE rel_node SET follow_version=follow_version AND version=?1,follow_pack_plan=follow_pack_plan AND pack_plan IS ?2,
        follow_test_plan=follow_test_plan AND test_plan IS ?3,version=?1,pack_plan=?2,test_plan=?3,tested=?4,packed=?5,status=nullif(?6,'')
        WHERE org=?7 AND id=?8",params![version,pack,test,tested,packed,status,org,key])?;
    Ok(json!({"target":key,"stamp":first}))
}
fn ticket(ctx: &Ctx) -> Result<Value> {
    let (db, org, b) = (ctx.db, ctx.org.id, &ctx.body);
    let t = selected(ctx, "ticket", &b["id"])?;
    let number = field(b, &t, "number", true)?;
    let title = field(b, &t, "title", true)?;
    let progress = field(b, &t, "progress", false)?;
    if count(db,"SELECT count(*) FROM rel_ticket WHERE org=? AND kind=? AND source=? AND number=? AND id<>?",
        params![org,text(&t["kind"]),text(&t["source"]),number,id(&t)])?>0{return err(409,"同一来源已有此编号，不能覆盖其他工单")}
    db.execute(
        "UPDATE rel_ticket SET number=?,title=?,progress=nullif(?,'') WHERE org=? AND id=?",
        params![number, title, progress, org, id(&t)],
    )?;
    Ok(json!({"ticket":id(&t)}))
}

fn origin(ctx: &Ctx) -> Result<Value> {
    let (db, org, b) = (ctx.db, ctx.org.id, &ctx.body);
    let f = selected(ctx, "feature", &b["id"])?;
    let oid = id(&selected(
        ctx,
        "node",
        b.get("origin").unwrap_or(&f["origin"]),
    )?);
    let fork = stamp(b.get("forked_at").unwrap_or(&f["forked_at"]))?;
    if fork.is_some()&&count(db,"SELECT count(*) FROM rel_revision v JOIN rel_route r ON r.revision=v.id AND r.org=v.org
        WHERE v.org=? AND v.feature=? AND r.merged<?",params![org,id(&f),fork])?>0{return err(400,"实际拉出不能晚于已有的实际合入时间")}
    db.execute("UPDATE rel_feature SET origin=?,forked_at=?,name=?,branch=?,subsystem=? WHERE org=? AND id=?",
        params![oid,fork,field(b,&f,"name",true)?,field(b,&f,"branch",true)?,field(b,&f,"subsystem",true)?,org,id(&f)])?;
    Ok(json!({"feature":id(&f),"origin":oid,"forked_at":fork}))
}

fn merge_time(merged: Option<&str>, fork: Option<&str>) -> Result<()> {
    if merged.zip(fork).is_some_and(|(a, b)| a < b) {
        return err(400, "实际合入不能早于特性拉出时间");
    }
    Ok(())
}
fn target(
    ctx: &Ctx,
    revision: i64,
    node: i64,
    when: Option<&str>,
    fork: Option<&str>,
) -> Result<i64> {
    let b = &ctx.body;
    let plan = stamp(&b["plan"])?;
    let merged = stamp(&b["merged"])?;
    merge_time(merged.as_deref(), fork)?;
    if ctx.db.execute("INSERT INTO rel_route(org,revision,target,feature_test_plan,plan,merged) VALUES(?,?,?,?,?,?)
        ON CONFLICT(org,revision,target) DO NOTHING",params![ctx.org.id,revision,node,when,plan,merged])?==0{
        return err(409,"此特性版本已关联该目标")
    }
    Ok(ctx.db.last_insert_rowid())
}
fn add_target(ctx: &Ctx) -> Result<Value> {
    let b = &ctx.body;
    let f = selected(ctx, "feature", &b["id"])?;
    let node = id(&selected(ctx, "node", &b["target"])?);
    let revision = one(
        ctx.db,
        "SELECT id FROM rel_revision WHERE org=? AND feature=? AND code=?",
        params![ctx.org.id, id(&f), text(&b["revision"])],
    )?
    .ok_or_else(|| Error::bad("请选择此特性的子系统节点"))?;
    let route = target(
        ctx,
        id(&revision),
        node,
        stamp(&b["time"])?.as_deref(),
        f["forked_at"].as_str(),
    )?;
    Ok(json!({"feature":id(&f),"route":route,"target":node}))
}

fn convert(ctx: &Ctx, source: &Value) -> Result<Value> {
    let (db, org, b) = (ctx.db, ctx.org.id, &ctx.body);
    ctx.a.require(db, "releases", "DELETE")?;
    let draft = selected(ctx, "node", &b["convert"])?;
    let key = id(&draft);
    if ["follow_version", "follow_pack_plan", "follow_test_plan"]
        .iter()
        .any(|k| draft[k] == 1)
        && count(
            db,
            "SELECT count(*) FROM rel_trunk WHERE org=? AND code=? AND inherit_from IS NOT NULL",
            params![org, text(&draft["trunk"])],
        )? > 0
    {
        return err(409, "请先取消该主干的继承");
    }
    if key == id(source)
        || b["target"] == key
        || draft["trunk"] != source["trunk"]
        || draft["code"] != draft["version"]
        || text(&draft["test_plan"]).is_empty()
        || ["pack_plan", "packed", "tested", "status"]
            .iter()
            .any(|k| !text(&draft[k]).is_empty())
    {
        return err(400, "只可将本主干的空白计划转为特性，来源和目标须另选节点");
    }
    if count(db,"SELECT EXISTS(SELECT 1 FROM rel_feature WHERE org=?1 AND origin=?2 UNION ALL
        SELECT 1 FROM rel_route WHERE org=?1 AND target=?2 UNION ALL SELECT 1 FROM rel_link WHERE org=?1 AND (verified_at=?2 OR delivered_at=?2))",[org,key])?>0{
        return err(409,"该版本已有关联记录，不能转为特性")
    }
    Ok(draft)
}

fn fork(ctx: &Ctx) -> Result<Value> {
    let (db, org, b) = (ctx.db, ctx.org.id, &ctx.body);
    let source = selected(ctx, "node", &b["origin"])?;
    let node = if b["target"].is_null() {
        None
    } else {
        Some(id(&selected(ctx, "node", &b["target"])?))
    };
    let draft = b
        .get("convert")
        .map(|_| convert(ctx, &source))
        .transpose()?;
    let version = text(&draft.as_ref().unwrap_or(b)["version"]);
    if version.is_empty()
        || version.chars().count() > 160
        || version.chars().any(|ch| ch < ' ')
        || version.contains(" / ")
    {
        return err(400, "请填写独立的特性版本号");
    }
    let when = stamp(if let Some(row) = &draft {
        &row["test_plan"]
    } else {
        &b["time"]
    })?;
    let forked = stamp(&b["forked_at"])?;
    if node.is_none()
        && (when.is_some() || !text(&b["plan"]).is_empty() || !text(&b["merged"]).is_empty())
    {
        return err(400, "请为转测或合入排期选择对应的目标版本");
    }
    if count(db,"SELECT EXISTS(SELECT 1 FROM rel_feature WHERE org=?1 AND code=?2 UNION ALL SELECT 1 FROM rel_revision WHERE org=?1 AND code=?2)",
        params![org,version])?!=0{return err(409,"此特性编号或版本号已存在")}
    let defaults = json!({"name":version,"branch":version,"subsystem":"特性分支"});
    let label = |k: &str| -> Result<String> {
        let s = field(b, &defaults, k, false)?;
        Ok(if s.is_empty() { text(&defaults[k]) } else { s }.to_owned())
    };
    db.execute("INSERT INTO rel_feature(org,code,name,branch,subsystem,origin,forked_at) VALUES(?,?,?,?,?,?,?)",
        params![org,version,label("name")?,label("branch")?,label("subsystem")?,id(&source),forked])?;
    let feature = db.last_insert_rowid();
    db.execute(
        "INSERT INTO rel_revision(org,feature,code) VALUES(?,?,?)",
        params![org, feature, version],
    )?;
    let route = node
        .map(|n| {
            target(
                ctx,
                db.last_insert_rowid(),
                n,
                when.as_deref(),
                forked.as_deref(),
            )
        })
        .transpose()?;
    if let Some(row) = &draft {
        db.execute("DELETE FROM rel_node WHERE org=? AND id=?", [org, id(row)])?;
    }
    Ok(
        json!({"feature":feature,"route":route,"origin":id(&source),"target":node,"stamp":when,"version":version}),
    )
}

fn delivery_route(ctx: &Ctx) -> Result<()> {
    let (db, org, b) = (ctx.db, ctx.org.id, &ctx.body);
    let key = b["id"]
        .as_i64()
        .ok_or_else(|| Error::bad("请选择交付记录"))?;
    let row = one(
        db,
        &format!("SELECT r.*,n.packed,f.forked_at {ROUTE} WHERE r.org=? AND r.id=?"),
        [org, key],
    )?
    .ok_or_else(|| Error(404, "找不到目标包".into()))?;
    let confirmed = b["confirmed"]
        .as_bool()
        .ok_or_else(|| Error::bad("请确认随包状态"))?;
    let planned = if let Some(v) = b.get("planned") {
        v.as_bool()
            .ok_or_else(|| Error::bad("请确认计划带入状态"))?
    } else {
        row["planned"] == 1
    };
    if ["plan", "merged"]
        .iter()
        .any(|k| b.get(k).is_some_and(|v| !v.is_string()))
    {
        return err(400, "日期格式不正确");
    }
    let time = |k: &str| stamp(b.get(k).unwrap_or(&row[k]));
    let plan = time("plan")?;
    let merged = time("merged")?;
    let transfer = time("feature_test_plan")?;
    merge_time(merged.as_deref(), row["forked_at"].as_str())?;
    if confirmed && (merged.is_none() || text(&row["packed"]).is_empty()) {
        return err(400, "确认随包需要实际合入时间与实际出包时间");
    }
    if !confirmed
        && row["confirmed"] == 1
        && count(
            db,
            "SELECT count(*) FROM rel_link WHERE org=? AND route=? AND delivery='已交付'",
            [org, key],
        )? > 0
    {
        return err(400, "请先核对并撤回已交付记录");
    }
    db.execute("UPDATE rel_route SET plan=?,merged=?,feature_test_plan=?,confirmed=?,planned=? WHERE org=? AND id=?",
        params![plan,merged,transfer,confirmed,planned,org,key])?;
    Ok(())
}
fn sr(ctx: &Ctx) -> Result<()> {
    let (db, org, b) = (ctx.db, ctx.org.id, &ctx.body);
    let key = b["id"]
        .as_i64()
        .ok_or_else(|| Error::bad("请选择交付记录"))?;
    let r=one(db,"SELECT r.confirmed,r.target,n.trunk FROM rel_link l JOIN rel_ticket t ON t.org=l.org AND t.id=l.ticket
        JOIN rel_route r ON r.org=l.org AND r.id=l.route JOIN rel_node n ON n.org=l.org AND n.id=r.target
        WHERE l.org=? AND l.id=? AND t.kind='sr'",[org,key])?.ok_or_else(||Error(404,"找不到该 SR 关联".into()))?;
    if [
        "strategy",
        "verification",
        "delivery",
        "evidence",
        "verified_node",
    ]
    .iter()
    .any(|k| !b[k].is_string())
    {
        return err(400, "请提交完整的 SR 状态");
    }
    let allowed = methods(db, org)?;
    let strategy = text(&b["strategy"]);
    if strategy.chars().count() > 160
        || strategy.split('+').any(|s| !allowed.iter().any(|m| m == s))
    {
        return err(400, "请勾选已有的验证策略，组合长度不能超过 160 字");
    }
    let status = text(&b["verification"]);
    let delivery = text(&b["delivery"]);
    let verified = match status {
        "未验证" => None,
        "已验证" | "验证中" => Some(id(&one(
            db,
            "SELECT id FROM rel_node WHERE org=? AND trunk=? AND code=?",
            params![org, text(&r["trunk"]), text(&b["verified_node"])],
        )?
        .ok_or_else(|| Error::bad("请指定验证节点"))?)),
        _ => return err(400, "验证状态不正确"),
    };
    let delivered = match delivery {
        "未交付" => None,
        "已交付" if r["confirmed"] == 1 => integer(&r["target"]),
        "已交付" => return err(400, "该特性尚未确认随包"),
        _ => return err(400, "交付状态不正确"),
    };
    let evidence = text(&b["evidence"]);
    if !evidence.is_empty() {
        let url = evidence
            .parse::<axum::http::Uri>()
            .map_err(|_| Error::bad("证据链接无效"))?;
        if evidence.chars().count() > 1024
            || !matches!(url.scheme_str(), Some("http" | "https"))
            || url.host().is_none_or(str::is_empty)
            || url.authority().is_some_and(|a| a.as_str().contains('@'))
        {
            return err(400, "证据链接仅支持完整的 HTTP 或 HTTPS 地址");
        }
    }
    db.execute("UPDATE rel_link SET strategy=?,verification=?,delivery=?,verified_at=?,delivered_at=?,evidence=? WHERE org=? AND id=?",
        params![strategy,status,delivery,verified,delivered,evidence,org,key])?;
    Ok(())
}
fn strategy(ctx: &Ctx) -> Result<()> {
    let name = text(&ctx.body["name"]);
    if !(1..=32).contains(&name.chars().count())
        || name.contains(['+', ',', '，', '、'])
        || name.chars().any(|c| c < ' ')
    {
        return err(400, "验证策略应为 1 至 32 字且不含分隔符");
    }
    if methods(ctx.db, ctx.org.id)?.iter().any(|v| v == name) {
        return err(400, "验证策略已存在");
    }
    ctx.db.execute(
        "INSERT INTO rel_strategy(org,name) VALUES(?,?)",
        params![ctx.org.id, name],
    )?;
    Ok(())
}
pub(super) fn route(ctx: &Ctx, op: &str, serial: i64) -> Result<Value> {
    ctx.a.require(ctx.db, "releases", "PATCH")?;
    if ctx.body["serial"].as_i64() != Some(serial) {
        return err(409, "版本数据已更新，请刷新后重试");
    }
    let mut report = match op {
        "node" => node(ctx)?,
        "ticket" => ticket(ctx)?,
        "origin" => origin(ctx)?,
        "fork" => fork(ctx)?,
        "target" => add_target(ctx)?,
        "sr" => {
            sr(ctx)?;
            json!({})
        }
        "route" => {
            delivery_route(ctx)?;
            json!({})
        }
        "strategy" => {
            strategy(ctx)?;
            json!({})
        }
        _ => return err(404, "没有该版本管理接口"),
    };
    trunks::advance(ctx.db, ctx.org.id)?;
    if matches!(op, "node" | "fork") {
        trunks::propagate(ctx)?
    }
    let meta = if matches!(op, "fork" | "target") {
        let mut m = report.clone();
        m["converted_from"] = ctx.body["convert"].clone();
        m
    } else {
        json!({"id":ctx.body["id"]})
    };
    ctx.audit().log(
        ctx.db,
        &format!("releases.{op}"),
        "release",
        ctx.org.id,
        "更新版本管理",
        meta,
    )?;
    report["serial"] = json!(serial + 1);
    Ok(report)
}
