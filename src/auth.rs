//! Session and authorization semantics are shared with the existing SQLite data.
use crate::{
    db::*,
    err,
    org::{id, Org},
    Call, Error, Result,
};
use axum::{
    response::{IntoResponse, Response},
    Json,
};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use chrono::{Duration, Local, NaiveDateTime};
use ring::{
    digest, pbkdf2,
    rand::{SecureRandom, SystemRandom},
};
use rusqlite::{params, Connection, TransactionBehavior};
use serde_json::{json, Value};
use std::num::NonZeroU32;

const USER:&str="SELECT u.id,u.username,u.employee_id,u.display_name,u.role,u.user_type,u.auth_source,
 u.classification_pending,u.suggested_org_unit_id,s.name AS suggested_org_unit_name,t.name AS user_type_name,
 u.org_unit_id,o.name AS org_unit_name,o.slug AS org_unit_slug,
 COALESCE(t.include_in_members,1) AS eligible_members,COALESCE(t.include_in_morning,1) AS eligible_morning,
 COALESCE(t.include_in_rules,1) AS eligible_rules,COALESCE(t.include_in_thanks,1) AS eligible_thanks,u.active,u.created_at
 FROM users u LEFT JOIN user_types t ON t.key=u.user_type LEFT JOIN org_units o ON o.id=u.org_unit_id
 LEFT JOIN org_units s ON s.id=u.suggested_org_unit_id WHERE u.active=1 AND u.id=?";
fn sha(value: &str) -> String {
    hex::encode(digest::digest(&digest::SHA256, value.as_bytes()))
}
fn cookie_hash(c: &Call) -> Option<String> {
    c.header("cookie")
        .split(';')
        .filter_map(|part| part.trim().strip_prefix("weekly_session="))
        .filter(|s| !s.is_empty())
        .next_back()
        .map(sha)
}
fn random<const N: usize>() -> Result<[u8; N]> {
    let mut bytes = [0; N];
    SystemRandom::new()
        .fill(&mut bytes)
        .map_err(|_| Error::internal())?;
    Ok(bytes)
}
fn verify(pass: &str, salt: &str, expected: &str) -> bool {
    hex::decode(expected).is_ok_and(|bytes| {
        bytes.len() == 32
            && pbkdf2::verify(
                pbkdf2::PBKDF2_HMAC_SHA256,
                NonZeroU32::new(120000).unwrap(),
                salt.as_bytes(),
                pass.as_bytes(),
                &bytes,
            )
            .is_ok()
    })
}
pub fn hash(pass: &str) -> Result<(String, String)> {
    let salt = hex::encode(random::<16>()?);
    let mut bytes = [0; 32];
    pbkdf2::derive(
        pbkdf2::PBKDF2_HMAC_SHA256,
        NonZeroU32::new(120000).unwrap(),
        salt.as_bytes(),
        pass.as_bytes(),
        &mut bytes,
    );
    Ok((salt, hex::encode(bytes)))
}
fn with_cookie(data: Value, token: &str, age: i64, https: bool) -> Response {
    let secure = if https { "; Secure" } else { "" };
    let cookie =
        format!("weekly_session={token}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict{secure}");
    ([("set-cookie", cookie)], Json(data)).into_response()
}
fn dt(v: &Value) -> Option<NaiveDateTime> {
    text(v).parse().ok()
}
fn stamp(t: NaiveDateTime) -> String {
    t.format("%Y-%m-%dT%H:%M:%S").to_string()
}

pub fn login(db: &mut Connection, c: &Call) -> Result<Response> {
    let body = c.body()?;
    let login = text(&body["username"]);
    let pass = body["password"].as_str().unwrap_or("");
    let username = login.to_lowercase();
    let now = Local::now().naive_local();
    let key = params![username, c.ip];
    let check_lock = |db: &Connection| -> Result<Value> {
        let attempt = one(
            db,
            "SELECT * FROM login_attempts WHERE username=? AND ip_address=?",
            key,
        )?
        .unwrap_or_default();
        if let Some(until) = dt(&attempt["locked_until"]).filter(|v| *v > now) {
            return err(
                429,
                format!(
                    "登录失败次数过多，请 {} 分钟后再试",
                    (until - now).num_minutes() + 1
                ),
            );
        }
        Ok(attempt)
    };
    check_lock(db)?;
    // Hash outside the write lock. Check both the lockout and the credential again before issuing a token.
    let record = one(
        db,
        "SELECT id,salt,password_hash FROM users WHERE lower(username)=lower(?) AND active=1",
        [login],
    )?
    .unwrap_or_default();
    let valid = verify(pass, text(&record["salt"]), text(&record["password_hash"]));
    let db = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let attempt = check_lock(&db)?;
    if !valid || count(&db,"SELECT count(*) FROM users WHERE id=? AND active=1 AND password_hash=? AND lower(username)=lower(?)",
        params![id(&record),text(&record["password_hash"]),login])?==0{
        let max=limit(&db,"login_max_attempts",5,3,20)?;
        let mins=limit(&db,"login_lock_minutes",15,1,1440)?;
        let start=dt(&attempt["window_started_at"]).filter(|t| now-*t<=Duration::minutes(mins));
        let failures=if start.is_some(){attempt["failed_count"].as_i64().unwrap_or(0)+1}else{1};
        let until=(failures>=max).then(||stamp(now+Duration::minutes(mins)));
        db.execute("INSERT INTO login_attempts(username,ip_address,failed_count,window_started_at,locked_until,updated_at)
            VALUES(?,?,?,?,?,?) ON CONFLICT(username,ip_address) DO UPDATE SET failed_count=excluded.failed_count,
            window_started_at=excluded.window_started_at,locked_until=excluded.locked_until,updated_at=excluded.updated_at",
            params![username,c.ip,failures,stamp(start.unwrap_or(now)),until,stamp(now)])?;
        db.commit()?;
        if until.is_some(){return err(429,format!("登录失败次数过多，账号已临时锁定 {mins} 分钟"))}
        return err(401,format!("账号或密码错误，还可尝试 {} 次",max-failures))
    }
    let user = one(&db, USER, [id(&record)])?.ok_or_else(Error::internal)?;
    db.execute(
        "DELETE FROM login_attempts WHERE username=? AND ip_address=?",
        key,
    )?;
    let timeout = limit(&db, "session_timeout_minutes", 480, 15, 43200)?;
    let token = URL_SAFE_NO_PAD.encode(random::<32>()?);
    db.execute("INSERT INTO auth_sessions(token_hash,user_id,ip_address,user_agent,created_at,last_seen_at,expires_at) VALUES(?,?,?,?,?,?,?)",
        params![sha(&token),id(&user),c.ip,c.header("user-agent").chars().take(500).collect::<String>(),stamp(now),stamp(now),stamp(now+Duration::minutes(timeout))])?;
    db.execute(
        "DELETE FROM auth_sessions WHERE revoked_at<?",
        [stamp(now - Duration::days(30))],
    )?;
    Audit {
        actor: Some(id(&user)),
        ip: &c.ip,
    }
    .log(
        &db,
        "auth.login",
        "session",
        id(&user),
        "用户登录",
        json!({}),
    )?;
    let mut data = identity(&db, &user, c)?;
    data["message"] = json!("登录成功");
    db.commit()?;
    Ok(with_cookie(data, &token, timeout * 60, c.https))
}
pub fn logout(db: &Connection, c: &Call) -> Result<Response> {
    if let Some(digest) = cookie_hash(c) {
        db.execute(
            "UPDATE auth_sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
            params![now(), digest],
        )?;
    }
    Ok(with_cookie(json!({"message":"已退出"}), "", 0, c.https))
}
pub struct Actor {
    pub user: Value,
    pub session: i64,
}
impl Actor {
    pub fn load(db: &Connection, c: &Call) -> Result<Self> {
        let guest = Self {
            user: Value::Null,
            session: 0,
        };
        let Some(digest) = cookie_hash(c) else {
            return Ok(guest);
        };
        let Some(s)=one(db,"SELECT id,user_id,expires_at,last_seen_at FROM auth_sessions WHERE token_hash=? AND revoked_at IS NULL",[digest])?
          else{return Ok(guest)};
        let now = Local::now().naive_local();
        let user = one(db, USER, [s["user_id"].clone()])?;
        if dt(&s["expires_at"]).is_none_or(|t| t <= now) || user.is_none() {
            db.execute(
                "UPDATE auth_sessions SET revoked_at=? WHERE id=? AND revoked_at IS NULL",
                params![stamp(now), id(&s)],
            )?;
            return Ok(guest);
        }
        if dt(&s["last_seen_at"]).is_none_or(|t| now - t >= Duration::seconds(60)) {
            let timeout = limit(db, "session_timeout_minutes", 480, 15, 43200)?;
            db.execute("UPDATE auth_sessions SET last_seen_at=?, expires_at=? WHERE id=? AND revoked_at IS NULL",
                params![stamp(now),stamp(now+Duration::minutes(timeout)),id(&s)])?;
        }
        Ok(Self {
            user: user.unwrap_or_default(),
            session: id(&s),
        })
    }
    pub fn uid(&self) -> Result<i64> {
        self.user["id"]
            .as_i64()
            .ok_or_else(|| Error(401, "登录状态已失效，请重新登录".into()))
    }
    pub fn admin(&self) -> Result<i64> {
        let uid = self.uid()?;
        if self.user["role"] != "admin" {
            return err(403, "仅管理员可操作");
        }
        Ok(uid)
    }
    pub fn root(&self, db: &Connection) -> Result<i64> {
        let uid = self.admin()?;
        if !access(db, &self.user)?.0 {
            return err(403, "只有根管理员可以执行此操作");
        }
        Ok(uid)
    }
    pub fn require(&self, db: &Connection, module: &str, method: &str) -> Result<()> {
        if method != "GET" {
            self.uid()?;
        }
        if self.user["role"] == "admin" {
            return Ok(());
        }
        let kind = if self.user.is_null() {
            "guest"
        } else {
            text(&self.user["user_type"])
        };
        let (column, label) = match method {
            "POST" => ("can_create", "新增"),
            "PATCH" => ("can_edit", "编辑"),
            "DELETE" => ("can_delete", "删除"),
            _ => ("can_view", "查看"),
        };
        let grant=one(db,"SELECT can_view,can_create,can_edit,can_delete FROM module_permissions WHERE user_type_key=? AND module_key=?",
            [kind,module])?.unwrap_or_default();
        if grant["can_view"] != 1 || grant[column] != 1 || (kind == "guest" && method != "GET") {
            if self.user.is_null() {
                return err(403, "访客无权查看该模块");
            }
            return err(403, format!("当前用户类型无权{label}该模块内容"));
        }
        Ok(())
    }
}
pub fn access(db: &Connection, u: &Value) -> Result<(bool, bool, bool)> {
    if u.is_null()
        || u["active"] != 1
        || u["classification_pending"] == 1
        || u["user_type"] == "guest"
    {
        return Ok((false, false, false));
    }
    let root = u["role"] == "admin"
        && count(
            db,
            "SELECT count(*) FROM atlas_authority WHERE singleton=1 AND user_id=?",
            [id(u)],
        )? > 0;
    let (any, edit): (bool, bool) = db.query_row(
        "SELECT count(*)>0,coalesce(max(mode='edit'),0) FROM atlas_grants WHERE user_id=?",
        [id(u)],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    Ok((root, root || any, root || edit))
}
pub fn identity(db: &Connection, user: &Value, c: &Call) -> Result<Value> {
    let admin = user["role"] == "admin";
    let kind = if user.is_null() {
        "guest"
    } else {
        text(&user["user_type"])
    };
    let grants=rows(db,"SELECT module_key,can_view,can_create,can_edit,can_delete FROM module_permissions WHERE user_type_key=?",[kind])?;
    let mut ops = json!({});
    for module in crate::types::CATALOG.iter() {
        let key = text(&module["key"]);
        let row = grants.iter().find(|g| g["module_key"] == key);
        if !admin && row.is_none() {
            continue;
        }
        let grant = |col: &str| {
            admin || (row.is_some_and(|g| g[col] == 1) && (col == "can_view" || kind != "guest"))
        };
        let create =
            grant("can_create") || (key == "processes" && !user.is_null() && grant("can_view"));
        ops[key] = json!({"view":grant("can_view"),"create":create,"edit":grant("can_edit"),"delete":grant("can_delete")});
    }
    let (root, view, edit) = access(db, user)?;
    ops["team-maps"] = json!({"view":view,"create":edit,"edit":edit,"delete":false});
    let mut modules: Vec<_> = crate::types::CATALOG
        .iter()
        .map(|m| text(&m["key"]))
        .filter(|&k| ops[k]["view"] == true)
        .collect();
    modules.sort_unstable();
    let permissions = json!({"isAdmin":admin,"canGrantTeamMaps":root,"canRestoreBackups":root,"canDownloadBackups":root,"userType":kind,"modules":modules,"operations":ops,
        "canManageUsers":admin,"canPublishRules":admin,"canRecordScores":admin,"canManageLinks":admin,"canManageSchedule":admin,
        "canManageMembers":admin,"canManageMeetingTopics":admin,"canManageAttendance":admin,"canManageSystem":admin,
        "canCreateMeeting":ops["meetings"]["create"]==true,"canPostThankYou":ops["thanks"]["create"]==true});
    Ok(
        json!({"user":user,"permissions":permissions,"organization":Org::load(db,user,c.header("x-team-org-path"))?.payload()}),
    )
}
pub fn sessions(db: &Connection, c: &Call, a: &Actor, revoke: Option<i64>) -> Result<Response> {
    let uid = a.uid()?;
    if let Some(s) = revoke {
        if db.execute(
            "UPDATE auth_sessions SET revoked_at=coalesce(revoked_at,?) WHERE id=? AND user_id=?",
            params![now(), s, uid],
        )? == 0
        {
            return err(404, "会话不存在");
        }
        Audit {
            actor: Some(uid),
            ip: &c.ip,
        }
        .log(
            db,
            "auth.session_revoke",
            "session",
            s,
            "用户撤销了登录会话",
            json!({}),
        )?;
        let data = json!({"message":"会话已退出","current_revoked":s==a.session});
        return Ok(if s == a.session {
            with_cookie(data, "", 0, c.https)
        } else {
            Json(data).into_response()
        });
    }
    let mut sessions = rows(
        db,
        "SELECT id,ip_address,user_agent,created_at,last_seen_at,expires_at FROM auth_sessions
        WHERE user_id=? AND revoked_at IS NULL AND expires_at>? ORDER BY last_seen_at DESC",
        params![uid, now()],
    )?;
    for s in &mut sessions {
        s["current"] = json!(id(s) == a.session);
        let agent = text(&s["user_agent"]);
        s["device"] = json!(if ["Mobile", "Android", "iPhone"]
            .iter()
            .any(|t| agent.contains(t))
        {
            "手机浏览器"
        } else if agent.contains("Windows") {
            "Windows 浏览器"
        } else if agent.contains("Macintosh") {
            "Mac 浏览器"
        } else {
            "浏览器会话"
        });
    }
    Ok(Json(json!({"sessions":sessions})).into_response())
}
pub fn password(db: &Connection, c: &Call, a: &Actor) -> Result<Value> {
    let uid = a.uid()?;
    let b = c.body()?;
    let old = b["old_password"].as_str().unwrap_or("");
    let new = b["new_password"].as_str().unwrap_or("");
    if old.is_empty() {
        return err(400, "请输入当前密码");
    }
    if new.chars().count() < 6 {
        return err(400, "新密码至少 6 位");
    }
    if b["confirm_password"] != new {
        return err(400, "两次输入的新密码不一致");
    }
    let row = one(
        db,
        "SELECT salt,password_hash FROM users WHERE id=? AND active=1",
        [uid],
    )?
    .ok_or_else(Error::internal)?;
    if !verify(old, text(&row["salt"]), text(&row["password_hash"])) {
        return err(400, "当前密码不正确");
    }
    let (salt, pw) = hash(new)?;
    db.execute(
        "UPDATE users SET salt=?,password_hash=? WHERE id=?",
        params![salt, pw, uid],
    )?;
    db.execute(
        "UPDATE auth_sessions SET revoked_at=? WHERE user_id=? AND id<>? AND revoked_at IS NULL",
        params![now(), uid, a.session],
    )?;
    Audit {
        actor: Some(uid),
        ip: &c.ip,
    }
    .log(
        db,
        "user.password",
        "user",
        uid,
        "用户修改了自己的密码",
        json!({}),
    )?;
    Ok(json!({"message":"密码已更新，其他设备已退出登录"}))
}
