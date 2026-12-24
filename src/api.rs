use crate::{
    auth::{self, Actor},
    backup,
    db::*,
    err,
    org::Org,
    App, Call, Error, Result,
};
use axum::{
    response::{IntoResponse, Response},
    Json,
};
use rusqlite::{params, Connection, TransactionBehavior};
use serde_json::{json, Value};

pub struct Ctx<'a> {
    pub db: &'a Connection,
    pub a: &'a Actor,
    pub org: Org,
    pub call: &'a Call,
    pub body: Value,
}
impl Ctx<'_> {
    pub fn dashboard_target(&self) -> Result<Option<i64>> {
        let user = self.call.q("user_id");
        if self.a.user["role"] != "admin" || matches!(user, "" | "0") {
            return Ok(None);
        }
        let key = user
            .parse::<i64>()
            .map_err(|_| Error::bad("工作台成员参数不正确"))?;
        if count(self.db, "SELECT count(*) FROM users WHERE id=? AND active=1 AND org_unit_id IN (SELECT value FROM json_each(?))",
            params![key, json!(self.org.visible)])? == 0 {
            return err(404,"当前团队范围内未找到该成员");
        }
        Ok(Some(key))
    }
    pub fn audit(&self) -> Audit<'_> {
        Audit {
            actor: self.a.user["id"].as_i64(),
            ip: &self.call.ip,
        }
    }
}
pub fn dispatch(app: &App, c: &Call) -> Result<Response> {
    let cfg = &app.config;
    let method = c.method.as_str();
    let path = c.path.as_str();
    let mut db = cfg
        .connect()
        .map_err(|_| Error(503, "数据库不可用".into()))?;
    let route = (method, path);
    match route {
        ("POST", "/api/login") => return auth::login(&mut db, c),
        ("POST", "/api/logout") => return auth::logout(&db, c),
        ("GET", "/api/health") => {
            let deep = c.q("deep") == "1";
            if deep {
                Actor::load(&db, c)?.admin()?;
            }
            if count(
                &db,
                "SELECT count(*) FROM sqlite_schema WHERE type='table' AND name='users'",
                [],
            )? != 1
                || (deep
                    && db.query_row("PRAGMA quick_check", [], |r| r.get::<_, String>(0))? != "ok")
            {
                return err(503, "数据库完整性检查失败");
            }
            return Ok(Json(
                json!({"status":"ok","database":"ok","check":if deep{"integrity"}else{"read"},
                "environment":cfg.environment,"release":cfg.release,"time":now(),"engine":"rust"}),
            )
            .into_response());
        }
        _ => {}
    }
    let parts = path
        .trim_start_matches("/api/")
        .split('/')
        .collect::<Vec<_>>();
    if let ("GET", ["links", key, "open"]) = (method, parts.as_slice()) {
        return crate::links::open(&mut db, c, key);
    }
    if parts[0] == "backups" {
        let a = Actor::load(&db, c)?;
        return backup::route(app, &mut db, c, &a);
    }
    if let ("GET", ["team-moment-images", key]) = (method, parts.as_slice()) {
        let a = Actor::load(&db, c)?;
        let tx = db.transaction()?;
        return crate::moments::image(&tx, c, &a, key);
    }
    let module = match (method, parts.as_slice()) {
        (
            "GET",
            ["me" | "org-context" | "sessions" | "feedback" | "audit-logs" | "org-units"
            | "settings"],
        )
        | ("PATCH", ["settings"])
        | ("GET", ["admin", "feedback"])
        | ("POST", ["feedback"])
        | ("DELETE", ["sessions", _])
        | ("PATCH", ["me", "password"]) => "",
        ("POST", ["org-units"]) | ("PATCH" | "DELETE", ["org-units", _]) => "org_edit",
        ("POST", ["users"]) | ("PATCH" | "DELETE", ["users", _]) => "accounts",
        (_, ["user-types", ..]) => "types",
        ("GET", ["archive", "years" | "search"]) => "archive",
        (
            _,
            ["process-templates"
            | "process-template-approvals"
            | "process-instances"
            | "process-instance-items", ..],
        ) => "processes",
        (_, ["team-maps", ..]) => "atlas",
        ("GET", ["reminders" | "recycle-bin"])
        | ("PATCH", ["reminders", "read"])
        | ("POST", ["recycle-bin", _, "restore"])
        | ("DELETE", ["recycle-bin", _]) => "utilities",
        ("GET" | "POST", ["members"])
        | ("PATCH", ["members", _])
        | ("POST", ["members", _, "posts"]) => "members",
        ("GET", ["users"]) | ("GET", ["users", "coordination"]) => "users",
        (
            _,
            ["meetings"
            | "meeting-topics"
            | "meeting-items"
            | "meeting-topic-types"
            | "meeting-topic-options", ..],
        ) => "meetings",
        ("GET" | "POST", ["team-moments"]) | ("PATCH" | "DELETE", ["team-moments", _]) => "moments",
        ("GET" | "POST", ["team-posts"])
        | ("GET" | "PATCH" | "DELETE", ["team-posts", _])
        | ("POST", ["team-posts", _, "replies" | "reactions"])
        | ("DELETE", ["team-replies", _])
        | ("POST", ["team-replies", _, "reactions"]) => "forum",
        ("GET" | "POST", ["links" | "link-categories"]) | ("PATCH" | "DELETE", ["links", _]) => {
            "links"
        }
        ("GET" | "POST", ["shifts" | "machines"])
        | ("DELETE", ["shifts" | "machines", _])
        | ("GET", ["dashboards", "shifts"]) => "shifts",
        (
            "GET",
            ["releases", "year" | "calendar" | "versions" | "branches" | "trunks" | "search" | "package"
            | "trace"],
        )
        | ("POST", ["releases", "trunk" | "inherit" | "fork" | "target"])
        | ("PATCH", ["releases", "node" | "ticket" | "origin" | "route" | "sr" | "strategy"])
        | ("POST" | "PATCH" | "DELETE", ["releases", "milestone"]) => "releases",
        ("GET", ["thank-you", "insights"])
        | ("GET" | "POST", ["thank-you"])
        | ("PATCH" | "DELETE", ["thank-you", _])
        | ("GET", ["dashboards", "thank-you"]) => "thanks",
        ("GET" | "POST", ["rules" | "scores"])
        | ("PATCH", ["scores", _])
        | ("GET", ["dashboards", "red-black"]) => "rules",
        ("GET" | "POST", ["morning-items"])
        | ("GET", ["morning-items", "report" | "version" | "month"])
        | ("GET", ["morning-items", _, "history"])
        | ("PATCH" | "DELETE", ["morning-items", _]) => "morning",
        (
            "GET",
            ["sso", "login" | "callback"]
            | ["auth", "oauth", "callback"]
            | ["releases", "template" | "sfds"],
        )
        | ("POST", ["sso", "diagnose"] | ["releases", "preview" | "apply" | "preset"]) => {
            drop(db);
            return app.legacy.call(cfg, c);
        }
        _ => return err(404, "接口不存在"),
    };
    let repairing = module == "releases" && !crate::releases::ready(&db)?;
    let mutating_read = (module == "forum" && parts.len() == 2 && c.q("view") != "refresh")
        || matches!(
            parts.as_slice(),
            ["morning-items"] | ["morning-items", "month"]
        );
    // A session refresh on a read must not promote a deferred SQLite snapshot
    // to a writer. Recheck identity under the write lock for all mutations.
    let read_only = method == "GET" && !mutating_read && !repairing;
    let reader = if read_only {
        Some(Actor::load(&db, c)?)
    } else {
        None
    };
    let tx = db.transaction_with_behavior(if read_only {
        TransactionBehavior::Deferred
    } else {
        TransactionBehavior::Immediate
    })?;
    let actor = match reader {
        Some(actor) => actor,
        None => Actor::load(&tx, c)?,
    };
    let scope = if !module.is_empty() {
        let org = Org::load(&tx, &actor.user, c.header("x-team-org-path"))?;
        org.require_path(c.header("x-team-org-path"))?;
        crate::team_reads::allow(&org, method, module)?;
        Some(org)
    } else { None };
    let shared = scope.as_ref().is_some_and(|org| org.selected["read_only"] == true);
    if !shared && !matches!(
        module,
        "" | "atlas" | "utilities" | "org_edit" | "accounts" | "types"
    ) {
        if matches!(
            (method, parts.as_slice()),
            (
                "POST",
                ["meetings", _, "attendance"] | ["process-templates" | "process-instances"]
            )
        ) {
            actor.uid()?;
            actor.require(&tx, module, "GET")?;
        } else {
            actor.require(
                &tx,
                if module == "forum" { "members" } else { module },
                method,
            )?;
        }
    }
    if repairing {
        crate::releases::repair(&tx)?;
    }
    let data = match route {
        ("GET", "/api/me") => {
            let mut d = auth::identity(&tx, &actor.user, c)?;
            d["settings"] = crate::settings::public(&tx, cfg)?;
            d
        }
        ("GET", "/api/org-context") => {
            Org::load(&tx, &actor.user, c.header("x-team-org-path"))?.payload()
        }
        ("GET", "/api/org-units") => {
            actor.admin()?;
            json!({"units":crate::org::units(&tx,false)?})
        }
        ("PATCH", "/api/me/password") => auth::password(&tx, c, &actor)?,
        (_, "/api/sessions") | ("DELETE", _) if parts[0] == "sessions" => {
            let sid = parts
                .get(1)
                .map(|v| v.parse().map_err(|_| Error::bad("会话编号无效")))
                .transpose()?;
            let result = auth::sessions(&tx, c, &actor, sid)?;
            tx.commit()?;
            return Ok(result);
        }
        (_, "/api/feedback" | "/api/admin/feedback") => feedback(&tx, c, &actor)?,
        ("GET", "/api/audit-logs") => {
            actor.admin()?;
            let limit = c.q("limit").parse::<i64>().unwrap_or(100).clamp(20, 500);
            let mut logs=rows(&tx,"SELECT l.*,u.display_name AS actor FROM audit_logs l LEFT JOIN users u ON u.id=l.user_id
                ORDER BY l.created_at DESC,l.id DESC LIMIT ?",[limit])?;
            for r in &mut logs {
                r["metadata"] = parse(&r["metadata"]);
                if r["metadata"].is_null() {
                    r["metadata"] = json!({});
                }
            }
            json!({"logs":logs})
        }
        ("GET" | "PATCH", "/api/settings") => {
            actor.admin()?;
            let changed = method == "PATCH";
            if changed {
                crate::settings::update(&tx, c, &actor, cfg)?;
            }
            let mut result = json!({"settings":crate::settings::list(&tx)?});
            tx.commit()?;
            if changed {
                app.legacy.invalidate_sso();
                result["message"] = json!("系统配置已更新");
            }
            return Ok(Json(result).into_response());
        }
        _ => {
            let org = scope.ok_or_else(|| Error::bad("团队上下文缺失"))?;
            // Share the importer's transaction and matching rules with the STAR worker.
            // Ordinary release pages and teams without a catalog stay native.
            if module == "releases"
                && matches!(parts.get(1), Some(&("fork" | "target" | "origin" | "ticket" | "sr" | "trace" | "search")))
                && ((method != "GET" && c.body()?.get("sfdsNo").is_some())
                    || count(&tx,"SELECT EXISTS(SELECT 1 FROM rel_sfds WHERE org=?)",[org.id])? > 0)
            {
                tx.commit()?;
                drop(db);
                return app.legacy.call(cfg, c);
            }
            // Keep authentication for the session, not for personal queries inside guest views.
            let guest = Actor { user: Value::Null, session: 0 };
            let ctx = Ctx {
                db: &tx,
                a: if shared { &guest } else { &actor },
                org,
                call: c,
                body: c.body()?,
            };
            match module {
                "utilities" => crate::utilities::route(&ctx, &parts)?,
                "accounts" => crate::accounts::route(&ctx, &parts)?,
                "types" => crate::types::route(&ctx, &parts)?,
                "org_edit" => crate::org_edit::route(&ctx, &parts)?,
                "archive" => crate::archive::route(&ctx, &parts)?,
                "processes" => crate::processes::route(&ctx, &parts)?,
                "atlas" => crate::atlas::route(&ctx, &parts)?,
                "members" => crate::members::route(&ctx, &parts)?,
                "users" => crate::members::users(&ctx, &parts)?,
                "morning" => crate::morning::route(&ctx, &parts)?,
                "rules" => crate::rules::route(&ctx, &parts)?,
                "thanks" => crate::thanks::route(&ctx, &parts)?,
                "releases" => crate::releases::route(&ctx, &parts)?,
                "shifts" => crate::shifts::route(&ctx, &parts)?,
                "links" => crate::links::route(&ctx, &parts)?,
                "forum" => crate::forum::route(&ctx, &parts)?,
                "moments" => crate::moments::route(&ctx, &parts)?,
                "meetings" => crate::meetings::route(&ctx, &parts)?,
                _ => return err(404, "接口不存在"),
            }
        }
    };
    tx.commit()?;
    if route == ("GET", "/api/me") && matches!(text(&actor.user["auth_source"]), "oauth2" | "oidc")
        && data["organization"]["selected"]["read_only"] != true {
        app.legacy.offer_sfds(cfg, c);
    }
    Ok(Json(data).into_response())
}

fn feedback(db: &Connection, c: &Call, a: &Actor) -> Result<Value> {
    let uid = a.uid()?;
    if c.path == "/api/admin/feedback" {
        a.admin()?;
        let q = c.q("q").trim();
        let page = c
            .query
            .get("page")
            .map_or(1, |s| s.parse::<i64>().unwrap_or(0));
        if !(1..=100000000).contains(&page) || q.chars().count() > 100 {
            return err(400, "页码或搜索内容无效");
        }
        let source="FROM system_feedback f LEFT JOIN users u ON u.id=f.user_id WHERE instr(lower(
            f.title||char(10)||f.details||char(10)||coalesce(u.display_name,'')||char(10)||coalesce(u.username,'')),lower(?))>0";
        let total = count(db, &format!("SELECT count(*) {source}"), [q])?;
        let items=rows(db,&format!("SELECT f.id,f.title,f.details,f.page,f.created_at,u.display_name,u.username {source}
            ORDER BY f.id DESC LIMIT 20 OFFSET ?"),params![q,(page-1)*20])?;
        return Ok(json!({"items":items,"total":total}));
    }
    if c.method == "GET" {
        return Ok(
            json!({"items":rows(db,"SELECT id,title,details,created_at FROM system_feedback WHERE user_id=? ORDER BY id DESC LIMIT 100",[uid])?}),
        );
    }
    let b = c.body()?;
    for (key, max) in [("title", 100), ("details", 3000), ("page", 500)] {
        if b.get(key)
            .is_some_and(|v| !v.is_string() || text(v).chars().count() > max)
            || (key != "page" && text(&b[key]).is_empty())
        {
            return err(400, format!("请检查反馈字段 {key}"));
        }
    }
    db.execute(
        "INSERT INTO system_feedback(user_id,title,details,page) VALUES(?,?,?,?)",
        params![
            uid,
            text(&b["title"]),
            text(&b["details"]),
            text(&b["page"])
        ],
    )?;
    Ok(json!({"id":db.last_insert_rowid()}))
}
