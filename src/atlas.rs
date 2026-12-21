//! Four-map permissions are account-specific. A subtree grant applies when
//! switching teams, never as permission to aggregate all descendant records.
use crate::{api::Ctx, auth, db::*, err, org::id, Error, Result};
use chrono::Months;
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::HashSet;
mod records;

const MAPS: [&str; 4] = ["business", "organization", "talent", "climate"];
fn map(kind: &str) -> Result<&'static str> {
    match kind {
        "goal" | "project" => Ok("business"),
        "role" => Ok("organization"),
        "assessment" | "milestone" | "follow" => Ok("talent"),
        "activity" | "reflection" => Ok("climate"),
        _ => err(400, "记录类型无效"),
    }
}
fn num(v: &Value) -> Result<i64> {
    let n = if let Some(s) = v.as_str() {
        if s.len() > 15 || !s.bytes().all(|b| b.is_ascii_digit()) {
            return err(400, "编号无效");
        }
        s.parse::<i64>().ok()
    } else {
        v.as_i64()
    };
    n.filter(|n| (1..1_000_000_000_000_000).contains(n))
        .ok_or_else(|| Error::bad("编号无效"))
}
fn pick<'a>(v: &'a Value, opts: &[&str]) -> Result<&'a str> {
    let s = v.as_str().unwrap_or("");
    if opts.contains(&s) {
        Ok(s)
    } else {
        err(400, "选项无效")
    }
}
fn visible(row: &Value, uid: i64) -> bool {
    row["kind"] != "follow" || row["visibility"] == "授权范围内" || row["author_id"] == uid
}
fn unpack(mut row: Value) -> Result<Value> {
    let Value::Object(payload) = parse(&row["payload"]) else {
        return err(500, "地图记录内容异常");
    };
    let fields = row.as_object_mut().ok_or_else(Error::internal)?;
    fields.remove("payload");
    for (k, v) in payload {
        fields.entry(k).or_insert(v);
    }
    Ok(row)
}
fn public(u: &Value) -> Value {
    json!({"id":u["id"],"name":u["name"],"parent_id":u["parent_id"],"path":u["path"]})
}
struct Access<'a> {
    ctx: &'a Ctx<'a>,
    uid: i64,
    root: bool,
    grants: Vec<Value>,
    people: Vec<Value>,
}
impl Access<'_> {
    fn personal(&self) -> bool {
        self.ctx.a.user["org_unit_id"] == self.ctx.org.id
            && self.grants.iter().any(|r| {
                r["map_key"] == "talent" && r["mode"] == "self" && r["org_id"] == self.ctx.org.id
            })
    }
    fn mode(&self, key: &str, org: i64) -> &'static str {
        if !self.ctx.org.ancestors.contains(&org)
            || !self.ctx.org.accessible.iter().any(|o| id(o) == org)
        {
            return "";
        }
        if self.root {
            return "edit";
        }
        let ancestors = &self.ctx.org.ancestors;
        let Some(index) = ancestors.iter().position(|n| *n == org) else {
            return "";
        };
        for mode in ["edit", "read", "self"] {
            if mode == "self" && !(key == "talent" && self.personal() && org == self.ctx.org.id) {
                continue;
            }
            if self.grants.iter().any(|r| {
                (r["map_key"] == key || r["map_key"] == "all")
                    && r["mode"] == mode
                    && (r["org_id"] == org
                        || (r["subtree"] == 1
                            && ancestors[index..].contains(&integer(&r["org_id"]).unwrap_or(0))))
            }) {
                return mode;
            }
        }
        ""
    }
    fn local(&self, key: &str) -> &'static str {
        self.mode(key, self.ctx.org.id)
    }
    fn read(&self, key: &str) -> bool {
        matches!(self.local(key), "edit" | "read")
    }
    fn upper(&self, key: &str) -> Vec<i64> {
        self.ctx
            .org
            .ancestors
            .iter()
            .copied()
            .filter(|&n| n != self.ctx.org.id && matches!(self.mode(key, n), "read" | "edit"))
            .collect()
    }
    fn own_member(&self) -> Option<i64> {
        self.people
            .iter()
            .find(|m| m["user_id"] == self.uid)
            .map(id)
    }
    fn outline(&self) -> Value {
        let org = &self.ctx.org;
        let mut maps = json!({});
        let mut allowed = false;
        for key in MAPS {
            let level = self.local(key);
            allowed |= !level.is_empty();
            for mode in ["read", "edit", "self"] {
                maps[key][mode] =
                    if level == mode || (mode == "self" && key == "talent" && self.personal()) {
                        json!([org.id])
                    } else {
                        json!([])
                    };
            }
        }
        json!({"root":self.root,"selected":org.id,"actor":self.uid,"maps":maps,
            "axes":["专业深度","问题解决","交付执行","协作影响","规划判断","培养他人"],
            "orgs":if allowed{vec![public(&org.selected)]}else{vec![]}})
    }
    fn grants(&self, parts: &[&str]) -> Result<Value> {
        if !self.root {
            return err(403, "只有根管理员可以执行此操作");
        }
        let ctx = self.ctx;
        let db = ctx.db;
        let b = &ctx.body;
        match (ctx.call.method.as_str(), parts) {
            ("GET", ["grants"]) => {
                let users=rows(db,"SELECT id,username,display_name,org_unit_id,active FROM users WHERE (active=1 AND classification_pending=0
                  AND user_type!='guest' OR id IN (SELECT user_id FROM atlas_grants)) AND id!=? ORDER BY display_name,username",[self.uid])?;
                Ok(
                    json!({"users":users,"orgs":ctx.org.accessible.iter().map(public).collect::<Vec<_>>(),
                    "grants":rows(db,"SELECT * FROM atlas_grants ORDER BY user_id,org_id,map_key",[])?}),
                )
            }
            ("DELETE", ["grants", raw]) => {
                let key = num(&json!(raw))?;
                let version = num(&b["version"])?;
                let row = one(
                    db,
                    "SELECT * FROM atlas_grants WHERE id=? AND version=?",
                    [key, version],
                )?
                .ok_or_else(|| Error(409, "授权已变化，请重新打开白名单".into()))?;
                db.execute("DELETE FROM atlas_grants WHERE id=?", [key])?;
                ctx.audit().log(
                    db,
                    "atlas.revoke",
                    "atlas_grant",
                    key,
                    "撤销地图授权",
                    json!({"target":row["user_id"],"org":row["org_id"],"map":row["map_key"]}),
                )?;
                Ok(json!({"revoked":true}))
            }
            ("POST", ["grants"]) => {
                let uid = num(&b["user_id"])?;
                let org = num(&b["org_id"])?;
                let user=one(db,"SELECT org_unit_id FROM users WHERE id=? AND active=1 AND classification_pending=0 AND user_type!='guest'",[uid])?;
                if uid == self.uid
                    || user.is_none()
                    || !ctx.org.accessible.iter().any(|u| id(u) == org)
                {
                    return err(400, "请选择已分类的有效账号和团队，根账号不需要授权");
                }
                let key = pick(
                    &b["map_key"],
                    &["all", "business", "organization", "talent", "climate"],
                )?;
                let mode = pick(&b["mode"], &["edit", "read", "self"])?;
                let tree = match b.get("subtree") {
                    None => false,
                    Some(v) if v == false || v == 0 => false,
                    Some(v) if v == true || v == 1 => true,
                    _ => return err(400, "组织范围无效"),
                };
                if mode == "self"
                    && (key != "talent" || tree || user.unwrap_or_default()["org_unit_id"] != org)
                {
                    return err(400, "本人填报仅限直属团队的人才地图");
                }
                let version = match b.get("version") {
                    None => 0,
                    Some(v) if v == 0 || v == "0" => 0,
                    Some(v) => num(v)?,
                };
                let old=one(db,"SELECT id,version FROM atlas_grants WHERE user_id=? AND org_id=? AND map_key=?",params![uid,org,key])?.unwrap_or_default();
                if integer(&old["version"]).unwrap_or(0) != version {
                    return err(409, "授权已变化，请重新打开白名单");
                }
                let gid = if old.is_null() {
                    db.execute("INSERT INTO atlas_grants(user_id,org_id,map_key,mode,subtree,granted_by,updated_at) VALUES(?,?,?,?,?,?,?)",
                        params![uid,org,key,mode,tree,self.uid,now()])?;
                    db.last_insert_rowid()
                } else {
                    db.execute("UPDATE atlas_grants SET mode=?,subtree=?,updated_at=?,version=version+1 WHERE id=?",params![mode,tree,now(),id(&old)])?;
                    id(&old)
                };
                ctx.audit().log(
                    db,
                    "atlas.grant",
                    "atlas_grant",
                    gid,
                    "更新地图授权",
                    json!({"target":uid,"org":org,"map":key,"mode":mode,"subtree":tree}),
                )?;
                Ok(json!({"id":gid,"version":version+1}))
            }
            _ => err(404, "四张地图接口不存在"),
        }
    }
    fn history(&self, key: i64) -> Result<Value> {
        let db = self.ctx.db;
        let row = unpack(
            one(db, "SELECT * FROM atlas_entries WHERE id=?", [key])?
                .ok_or_else(|| Error(404, "记录不存在".into()))?,
        )?;
        if !visible(&row, self.uid) {
            return err(404, "记录不存在");
        }
        let level = self.local(map(text(&row["kind"]))?);
        if row["org_id"] != self.ctx.org.id
            || level.is_empty()
            || (level == "self" && !self.own_member().is_some_and(|mid| row["member_id"] == mid))
        {
            return err(403, "不在该地图及组织的授权范围内");
        }
        let versions = rows(
            db,
            "SELECT snapshot FROM atlas_versions WHERE entry_id=? ORDER BY version DESC",
            [key],
        )?
        .iter()
        .map(|r| parse(&r["snapshot"]))
        .filter(|v| v.is_object() && visible(v, self.uid))
        .collect::<Vec<_>>();
        Ok(json!({"versions":versions}))
    }
    fn entries(&self, kinds: &[&str], person: Option<i64>) -> Result<Vec<Value>> {
        let mut entries=rows(self.ctx.db,"SELECT * FROM atlas_entries WHERE org_id=?1 AND kind IN (SELECT value FROM json_each(?2))
            AND (?3 IS NULL OR member_id=?3) ORDER BY day DESC,id DESC",params![self.ctx.org.id,json!(kinds),person])?
            .into_iter().map(unpack).collect::<Result<Vec<_>>>()?;
        entries.retain(|r| visible(r, self.uid));
        Ok(entries)
    }
    fn references(&self, key: &str, entries: &[Value]) -> Result<Vec<Value>> {
        let editable = self.local(key) == "edit";
        let linked: HashSet<i64> = entries
            .iter()
            .flat_map(|v| ["role_id", "goal_id", "parent_role_id"].map(|k| integer(&v[k])))
            .flatten()
            .collect();
        let mut refs = vec![];
        if editable || !linked.is_empty() {
            for kind in ["goal", "role"] {
                if kind == "goal" && key != "business" {
                    continue;
                }
                let groups = self.upper(map(kind)?);
                if groups.is_empty() {
                    continue;
                }
                let values=rows(self.ctx.db,"SELECT e.id,e.kind,o.name AS team,json_extract(e.payload,'$.title') AS title FROM atlas_entries e
                    JOIN org_units o ON o.id=e.org_id WHERE e.kind=? AND e.org_id IN (SELECT value FROM json_each(?)) ORDER BY e.org_id,e.day DESC,e.id DESC",
                    params![kind,json!(groups)])?;
                refs.extend(
                    values
                        .into_iter()
                        .filter(|r| editable || linked.contains(&id(r))),
                );
            }
        }
        Ok(refs)
    }
    fn view(&self, key: &str) -> Result<Value> {
        let mut out = self.outline();
        let mode = self.local(key);
        if mode.is_empty() {
            return err(403, "未获得该地图授权");
        }
        let people = self
            .people
            .iter()
            .filter(|m| mode != "self" || m["user_id"] == self.uid)
            .collect::<Vec<_>>();
        out["people"] = json!(people);
        let entries = match key {
            "talent" => {
                let own = self.own_member();
                let member = match self.ctx.call.q("member") {
                    "" => own.or_else(|| people.first().map(|m| id(m))),
                    s => Some(num(&json!(s))?),
                };
                if member.is_some_and(|mid| !people.iter().any(|m| id(m) == mid)) {
                    return err(403, "成员不在授权范围内");
                }
                out["member"] = json!(member);
                out["own_member"] = json!(own);
                out["roles"] = if member.is_some() && self.read("organization") {
                    json!(self.entries(&["role"], None)?)
                } else {
                    json!([])
                };
                if member.is_some() {
                    self.entries(&["assessment", "follow", "milestone"], member)?
                } else {
                    vec![]
                }
            }
            "climate" => {
                self.climate(&mut out)?;
                let month = text(&out["month"]);
                self.entries(&["activity", "reflection"], None)?
                    .into_iter()
                    .filter(|r| text(&r["day"]).starts_with(month))
                    .collect()
            }
            "business" => {
                out["related"] = if self.read("organization") {
                    json!(self.entries(&["role"], None)?)
                } else {
                    json!([])
                };
                let mut latest = vec![];
                if self.read("talent") {
                    let mut seen = HashSet::new();
                    for r in self.entries(&["assessment"], None)? {
                        if seen.insert(integer(&r["member_id"])) {
                            latest.push(json!({"member_id":r["member_id"],"levels":r["levels"],"day":r["day"]}));
                        }
                    }
                }
                out["abilities"] = json!(latest);
                self.entries(&["goal", "project"], None)?
            }
            "organization" => {
                out["related"] = if self.read("business") {
                    json!(self.entries(&["project"], None)?)
                } else {
                    json!([])
                };
                self.entries(&["role"], None)?
            }
            _ => return err(404, "四张地图接口不存在"),
        };
        if key != "climate" {
            out["references"] = json!(self.references(key, &entries)?);
        }
        out["entries"] = Value::Array(entries);
        Ok(out)
    }
    fn climate(&self, out: &mut Value) -> Result<()> {
        let ctx = self.ctx;
        let month = match ctx.call.q("month") {
            "" => today().format("%Y-%m").to_string(),
            s => s.into(),
        };
        if !(("1900-01"..="2099-12").contains(&month.as_str())) {
            return err(400, "月份无效");
        }
        let d = date(&format!("{month}-01"))?;
        let start = (d - Months::new(5)).to_string();
        let end = (d + Months::new(1)).to_string();
        let mut months = json!({});
        for n in 0..6 {
            months[(d - Months::new(n)).format("%Y-%m").to_string()] =
                json!({"activity":0,"thanks":0,"moments":0});
        }
        let mut events = vec![];
        let mut sources = json!({"activity":true});
        for (key,sql) in [
            ("activity","SELECT id,day,json_extract(payload,'$.title') AS title,org_id FROM atlas_entries WHERE kind='activity' AND org_id=?1 AND day>=?2 AND day<?3"),
            ("moments","SELECT id,event_date AS day,title,org_unit_id AS org_id FROM team_moments WHERE deleted_at IS NULL AND org_unit_id=?1 AND event_date>=?2 AND event_date<?3"),
            ("thanks","SELECT substr(v.created_at,1,7) AS day,count(*) AS total FROM thank_you_votes v JOIN users g ON g.id=v.voter_id JOIN users r ON r.id=v.receiver_id
                WHERE (g.org_unit_id=?1 OR r.org_unit_id=?1) AND v.created_at>=?2 AND v.created_at<?3 GROUP BY day")
        ]{
            if key!="activity"{
                sources[key]=json!(ctx.a.require(ctx.db,key,"GET").is_ok());
                if sources[key]!=true{continue;}
            }
            for mut row in rows(ctx.db,sql,params![ctx.org.id,start,end])?{
                let bucket=text(&row["day"]).get(..7).unwrap_or("");
                if months.get(bucket).is_none(){continue;}
                let total=integer(&months[bucket][key]).unwrap_or(0)+integer(&row["total"]).unwrap_or(1);
                months[bucket][key]=json!(total);
                if bucket==month && key!="thanks"{row["source"]=json!(key);events.push(row);}
            }
        }
        events.sort_by(|a, b| (text(&b["day"]), id(b)).cmp(&(text(&a["day"]), id(a))));
        out["sources"] = sources;
        out["months"] = months;
        out["month"] = json!(month);
        out["events"] = Value::Array(events);
        Ok(())
    }
}

pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    let uid = ctx.a.uid()?;
    let (root, allowed, _) = auth::access(ctx.db, &ctx.a.user)?;
    if !allowed {
        return err(403, "此账号未获得四张地图授权");
    }
    ctx.org.require_path(ctx.call.header("x-team-org-path"))?;
    if !matches!(ctx.call.q("scope"), "" | "self" | "tree") {
        return err(400, "组织范围无效");
    }
    let grants = rows(ctx.db, "SELECT * FROM atlas_grants WHERE user_id=?", [uid])?;
    let people=rows(ctx.db,"SELECT m.id,m.name,m.title,u.id AS user_id,u.org_unit_id AS org_id FROM members m JOIN users u ON m.user_id=u.id
        LEFT JOIN user_types t ON t.key=u.user_type WHERE m.active=1 AND u.active=1 AND u.classification_pending=0 AND u.user_type!='guest'
        AND coalesce(t.include_in_members,1)=1 AND u.org_unit_id=? ORDER BY m.sort_order,m.name,m.id",[ctx.org.id])?;
    let a = Access {
        ctx,
        uid,
        root,
        grants,
        people,
    };
    let tail = &parts[1..];
    match (ctx.call.method.as_str(), tail) {
        (_, ["grants", ..]) => a.grants(tail),
        ("GET", []) => Ok(a.outline()),
        ("GET", [key]) if MAPS.contains(key) => a.view(key),
        ("POST", ["entries"]) => records::save(&a, None),
        ("PATCH", ["entries", key]) => records::save(&a, Some(num(&json!(key))?)),
        ("GET", ["entries", key, "history"]) => a.history(num(&json!(key))?),
        _ => err(404, "四张地图接口不存在"),
    }
}
