//! Validate map-specific payloads before recording both the current row and an immutable snapshot.
use super::*;

fn optional(v: &Value) -> Result<Option<i64>> {
    if v.is_null() || v == "" || v == 0 {
        Ok(None)
    } else {
        num(v).map(Some)
    }
}
fn person(a: &Access, old: &Value, field: &str) -> Result<Option<i64>> {
    let v = &a.ctx.body[field];
    let mid = optional(v)?;
    if mid.is_some_and(|key| old[field] != key && !a.people.iter().any(|m| id(m) == key)) {
        return err(400, "请选择当前团队的在册员工");
    }
    Ok(mid)
}
fn linked(a: &Access, old: &Value, field: &str, kind: &str, upper: bool) -> Result<Option<i64>> {
    let Some(key) = optional(&a.ctx.body[field])? else {
        return Ok(None);
    };
    if old[field] == key {
        return Ok(Some(key));
    }
    let map = map(kind)?;
    let mut orgs = a.upper(map);
    if !upper && a.read(map) {
        orgs.push(a.ctx.org.id);
    }
    if count(a.ctx.db,"SELECT count(*) FROM atlas_entries WHERE id=? AND kind=? AND org_id IN (SELECT value FROM json_each(?))",
         params![key,kind,json!(orgs)])?==0{return err(403,"关联目标或岗位不在可用范围内");}
    if field=="parent_role_id" && !old.is_null() && count(a.ctx.db,"WITH RECURSIVE chain(id) AS (SELECT ?1 UNION
        SELECT e.parent_role_id FROM atlas_entries e JOIN chain c ON c.id=e.id WHERE e.parent_role_id IS NOT NULL)
        SELECT count(*) FROM chain WHERE id=?2",[key,id(old)])?>0{
        return err(400,"不能把岗位移动到自己或自己的下级岗位下");
    }
    Ok(Some(key))
}

fn payload(a: &Access, kind: &str, old: &Value, day: &str) -> Result<Value> {
    let b = &a.ctx.body;
    let mut payload = json!({});
    let fields: &[&str] = match kind {
        "goal" => {
            let mode = match b.get("mode") {
                None => "量化目标",
                Some(v) => pick(v, &["定性目标", "量化目标"])?,
            };
            payload["mode"] = json!(mode);
            if mode == "定性目标" {
                payload["stage"] = json!(pick(
                    &b["stage"],
                    &["计划中", "进行中", "受阻", "待验收", "已验收"]
                )?);
                &["title", "due", "criteria", "update_note"]
            } else {
                &[
                    "title", "baseline", "current", "target", "unit", "measure", "due",
                ]
            }
        }
        "project" => &["title", "output", "due", "state"],
        "role" => &[
            "title",
            "requirements",
            "backup",
            "mentor",
            "readiness",
            "plan",
            "review",
        ],
        "assessment" => &["levels", "evidence"],
        "milestone" => &["title", "note", "outcome"],
        "follow" => &["title", "note", "next_action", "review", "visibility"],
        "activity" => &["title", "note"],
        "reflection" => &["note"],
        _ => return err(400, "记录类型无效"),
    };
    for &k in fields {
        let v = &b[k];
        payload[k] = match k {
            "levels" | "requirements" => {
                if !v.as_array().is_some_and(|list| {
                    list.len() == 6 && list.iter().all(|n| matches!(n.as_i64(), Some(1..=5)))
                }) {
                    return err(400, "六项能力均需填写 1 至 5 的整数");
                }
                v.clone()
            }
            "baseline" | "current" | "target" => {
                let number = v
                    .as_f64()
                    .or_else(|| text(v).parse().ok())
                    .filter(|n| n.is_finite() && n.abs() <= 1e15)
                    .ok_or_else(|| Error::bad("基线、当前值和目标值必须是有效数字"))?;
                json!(number)
            }
            "due" | "review" => {
                if k == "review" && (v.is_null() || v == "") {
                    json!("")
                } else {
                    let d = date(v.as_str().unwrap_or(""))?.to_string();
                    if d.as_str() < day {
                        return err(400, "截止或复核日期不能早于开始日期");
                    }
                    json!(d)
                }
            }
            "mentor" | "backup" => json!(person(a, old, k)?),
            "readiness" => json!(pick(v, &["待培养", "培养中", "可接任"])?),
            "state" => json!(pick(v, &["计划中", "进行中", "已完成", "受阻"])?),
            "visibility" => json!(pick(v, &["仅记录人", "授权范围内"])?),
            _ => {
                let size = if matches!(k, "title" | "unit") {
                    100
                } else {
                    1200
                };
                let required = matches!(k, "title" | "unit" | "note" | "criteria" | "evidence");
                if (!v.is_null() && !v.is_string())
                    || text(v).chars().count() > size
                    || (required && text(v).is_empty())
                {
                    let name = match k {
                        "title" => "名称",
                        "unit" => "单位",
                        "note" => "记录",
                        "criteria" => "验收标准",
                        "evidence" => "评估依据",
                        _ => "内容",
                    };
                    return err(400, format!("请检查{name}，最多 {size} 字"));
                }
                json!(text(v))
            }
        };
    }
    Ok(payload)
}
pub(super) fn save(a: &Access, key: Option<i64>) -> Result<Value> {
    let ctx = a.ctx;
    let db = ctx.db;
    let b = &ctx.body;
    let old = if let Some(id) = key {
        unpack(
            one(db, "SELECT * FROM atlas_entries WHERE id=?", [id])?
                .ok_or_else(|| Error(404, "记录不存在".into()))?,
        )?
    } else {
        Value::Null
    };
    let source = if key.is_some() { &old } else { b };
    let kind = text(&source["kind"]);
    let org = num(&source["org_id"])?;
    let group = map(kind)?;
    if org != ctx.org.id {
        return err(403, "不在该地图及组织的授权范围内");
    }
    if a.local(group) != "edit"
        && (!a.personal()
            || !matches!(kind, "milestone" | "follow")
            || Some(num(&b["member_id"])?) != a.own_member()
            || (key.is_some() && old["author_id"] != a.uid))
    {
        return err(403, "不在该地图及组织的授权范围内");
    }
    if key.is_some() {
        if kind == "follow" && old["author_id"] != a.uid {
            return err(403, "沟通纪要仅记录人可以修改");
        }
        if old["version"] != num(&b["version"])? {
            return err(409, "记录已更新，请刷新后再编辑");
        }
        if kind == "assessment" {
            return err(409, "评估快照不可覆盖，请新增下一次评估");
        }
        if b.get("kind").is_some_and(|v| v != kind)
            || b.get("org_id")
                .map(num)
                .transpose()?
                .is_some_and(|n| n != org)
        {
            return err(400, "不能更换记录类型或团队");
        }
    }
    let day = date(b["day"].as_str().unwrap_or(""))?.to_string();
    let mid = person(a, &old, "member_id")?;
    if group == "talent" && (mid.is_none() || (key.is_some() && mid != integer(&old["member_id"])))
    {
        return err(400, "请选择成员且不能更换人才记录的归属员工");
    }
    let goal = if group == "business" {
        linked(a, &old, "goal_id", "goal", kind == "goal")?
    } else {
        None
    };
    let role = if matches!(kind, "project" | "assessment") {
        linked(a, &old, "role_id", "role", false)?
    } else {
        None
    };
    let parent = if kind == "role" {
        linked(a, &old, "parent_role_id", "role", false)?
    } else {
        None
    };
    let fields = payload(a, kind, &old, &day)?;
    if kind == "role" && mid.is_some_and(|v| fields["backup"] == v) {
        return err(400, "主岗与后备不能是同一人");
    }
    let stamp = now();
    let eid = if let Some(eid) = key {
        db.execute("UPDATE atlas_entries SET member_id=?,goal_id=?,role_id=?,parent_role_id=?,day=?,payload=?,updated_at=?,version=version+1
            WHERE id=? AND org_id=?",params![mid,goal,role,parent,day,fields,stamp,eid,org])?;
        eid
    } else {
        db.execute("INSERT INTO atlas_entries(kind,org_id,member_id,goal_id,role_id,parent_role_id,day,payload,author_id,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)",params![kind,org,mid,goal,role,parent,day,fields,a.uid,stamp])?;
        db.last_insert_rowid()
    };
    let row = unpack(
        one(db, "SELECT * FROM atlas_entries WHERE id=?", [eid])?.ok_or_else(Error::internal)?,
    )?;
    let version = integer(&row["version"]).ok_or_else(Error::internal)?;
    db.execute("INSERT INTO atlas_versions(entry_id,version,actor_id,changed_at,snapshot) VALUES(?,?,?,?,?)",params![eid,version,a.uid,stamp,row])?;
    ctx.audit().log(
        db,
        "atlas.save",
        "atlas_entry",
        eid,
        "更新四张地图记录",
        json!({"org":org,"kind":kind,"version":version}),
    )?;
    Ok(json!({"id":eid,"version":version}))
}
