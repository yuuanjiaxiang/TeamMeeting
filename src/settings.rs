//! Application settings and public SSO readiness. Environment variables take
//! precedence. Never return the secret or store its value in the audit log.
use crate::{auth::Actor, db::*, err, Call, Error, Result};
use axum::http::Uri;
use rusqlite::{params, Connection};
use serde_json::{json, Value};
use std::{collections::HashMap, env, sync::LazyLock};

static DEFAULTS: LazyLock<Vec<[String; 5]>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../team_loop/default_settings.json"))
        .expect("default settings")
});
const URLS: [(&str, &str); 5] = [
    ("sso_issuer_url", "OIDC Issuer"),
    ("sso_redirect_uri", "OIDC 回调地址"),
    ("sso_authorization_url", "OAuth2 授权地址"),
    ("sso_token_url", "OAuth2 Token 地址"),
    ("sso_userinfo_url", "OAuth2 用户信息地址"),
];
fn flag(v: &str) -> bool {
    matches!(
        v.to_lowercase().as_str(),
        "1" | "true" | "on" | "yes" | "启用"
    )
}
fn effective(key: &str, value: &str) -> String {
    env::var(format!("TEAM_LOOP_{}", key.to_uppercase()))
        .unwrap_or_else(|_| value.to_owned())
        .trim()
        .to_owned()
}
pub fn list(db: &Connection) -> Result<Vec<Value>> {
    let mut settings=rows(db,"SELECT s.*,u.display_name AS updated_by_name FROM system_settings s LEFT JOIN users u ON u.id=s.updated_by ORDER BY s.key",[])?;
    for v in &mut settings {
        if v["value_type"] == "password" || v["key"] == "sso_client_secret" {
            v["configured"] = json!(!effective(text(&v["key"]), text(&v["value"])).is_empty());
            v["value"] = json!("");
        }
    }
    Ok(settings)
}

struct Settings(HashMap<String, String>);
impl Settings {
    fn load(db: &Connection) -> Result<Self> {
        let mut q = db.prepare("SELECT key,value FROM system_settings")?;
        let mut data = q
            .query_map([], |row| {
                Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
            })?
            .collect::<rusqlite::Result<HashMap<_, _>>>()?;
        for [key, _, default, _, _] in DEFAULTS.iter() {
            let v = data.entry(key.clone()).or_insert_with(|| default.clone());
            if key.starts_with("sso_") {
                *v = effective(key, v);
            }
        }
        Ok(Self(data))
    }
    fn get(&self, key: &str) -> &str {
        self.0.get(key).map(String::as_str).unwrap_or_default()
    }
    fn manual(&self) -> bool {
        self.get("sso_mode").eq_ignore_ascii_case("manual")
    }
    fn missing(&self) -> Vec<&'static str> {
        let mut missing = vec![];
        match self.get("sso_profile").to_lowercase().as_str() {
            "" | "standard" => {}
            "sicarrier" => {
                if !self.manual() {
                    missing.push("Sicarrier 手动 OAuth2 配置方式")
                }
                if self.get("sso_client_secret").is_empty() {
                    missing.push("Sicarrier Client Secret")
                }
            }
            _ => missing.push("有效的身份平台协议"),
        }
        if self.get("sso_client_id").is_empty() {
            missing.push("Client ID")
        }
        if self.manual() {
            for (k, label) in &URLS[2..] {
                if self.get(k).is_empty() {
                    missing.push(*label)
                }
            }
        } else if self.get("sso_issuer_url").trim_end_matches('/').is_empty() {
            missing.push("OIDC Issuer 地址")
        }
        missing
    }
    fn validate(&self, db: &Connection, cfg: &Config) -> Result<()> {
        if !flag(self.get("sso_enabled")) {
            return Ok(());
        }
        let missing = self.missing();
        if !missing.is_empty() {
            return err(
                400,
                format!("启用企业 SSO 前必须配置 {}", missing.join("、")),
            );
        }
        for (k, label) in URLS {
            if k == "sso_redirect_uri" || (k != "sso_issuer_url") == self.manual() {
                validate_url(self.get(k), label, cfg.secure)?;
            }
        }
        if flag(self.get("sso_auto_provision"))
            && count(
                db,
                "SELECT count(*) FROM user_types WHERE key='guest' AND active=1",
                [],
            )? == 0
        {
            return err(400, "启用 SSO 自动建号前必须保留访客权限模板");
        }
        Ok(())
    }
}
pub fn public(db: &Connection, cfg: &Config) -> Result<Value> {
    let s = Settings::load(db)?;
    let mut out = json!({});
    for k in [
        "app_brand_name",
        "app_team_name",
        "red_black_show_black_points",
        "red_black_show_black_details",
    ] {
        out[k] = json!(s.get(k));
    }
    let label = s.get("sso_button_label");
    out["sso_button_label"] = json!(if label.is_empty() {
        "企业 SSO 登录"
    } else {
        label
    });
    let enabled = flag(s.get("sso_enabled"));
    for (k, v) in [
        ("sso_enabled", enabled),
        ("sso_ready", enabled && s.missing().is_empty()),
        ("sso_auto_login", flag(s.get("sso_auto_login"))),
        ("https_required", cfg.secure),
    ] {
        out[k] = json!(if v { "1" } else { "0" });
    }
    Ok(out)
}

fn validate_url(v: &str, label: &str, secure: bool) -> Result<()> {
    if v.is_empty() {
        return Ok(());
    }
    let invalid = || Error::bad(format!("{label}不是合法的 HTTP 地址"));
    let uri = v.parse::<Uri>().map_err(|_| invalid())?;
    let scheme = uri.scheme_str().ok_or_else(invalid)?;
    let host = uri.host().filter(|s| !s.is_empty()).ok_or_else(invalid)?;
    if !matches!(scheme, "http" | "https") || v.contains('\\') || v.contains('#') {
        return Err(invalid());
    }
    if uri.authority().is_some_and(|a| a.as_str().contains('@')) {
        return err(400, format!("{label}不能包含账号或密码"));
    }
    if secure
        && scheme != "https"
        && !matches!(
            host.to_lowercase().as_str(),
            "127.0.0.1" | "localhost" | "[::1]"
        )
    {
        return err(400, format!("{label}必须使用 HTTPS"));
    }
    Ok(())
}
pub fn update(db: &Connection, call: &Call, a: &Actor, cfg: &Config) -> Result<()> {
    let uid = a.admin()?;
    let body = call.body()?;
    let data = body["settings"]
        .as_object()
        .or_else(|| body.as_object())
        .filter(|m| !m.is_empty())
        .ok_or_else(|| Error::bad("没有可更新配置"))?;
    let mut keys = vec![];
    for (k, v) in data {
        let Some([_, _, _, kind, _]) = DEFAULTS.iter().find(|r| r[0] == *k) else {
            continue;
        };
        let mut normalized = match v {
            Value::Number(_) | Value::Bool(_) => v.to_string(),
            Value::String(_) | Value::Null => text(v).to_owned(),
            _ => return err(400, format!("{k} 配置值无效")),
        };
        match kind.as_str() {
            "password" if normalized.is_empty() => continue,
            "number" => {
                let n = normalized
                    .parse::<f64>()
                    .ok()
                    .filter(|n| n.is_finite() && *n < i64::MAX as f64)
                    .ok_or_else(|| Error::bad(format!("{k} 必须是数字")))?;
                normalized = (n.max(0.) as i64).to_string();
            }
            "boolean" => normalized = i32::from(flag(&normalized)).to_string(),
            _ => {}
        }
        if let Some((_, label)) = URLS.iter().find(|(key, _)| key == k) {
            validate_url(&normalized, label, cfg.secure)?;
        }
        match k.as_str() {
            "sso_mode" if !matches!(normalized.as_str(), "discovery" | "manual") => {
                return err(400, "OAuth2 配置方式不正确")
            }
            "sso_profile" if !matches!(normalized.as_str(), "standard" | "sicarrier") => {
                return err(400, "身份平台协议不正确")
            }
            "sso_default_user_type" => normalized = "guest".into(),
            _ => {}
        }
        if k.starts_with("sso_")
            && normalized != setting(db, k, "")?
            && !crate::auth::access(db, &a.user)?.0
        {
            return err(403, "只有根管理员可以更改登录身份源");
        }
        db.execute(
            "UPDATE system_settings SET value=?,updated_by=?,updated_at=? WHERE key=?",
            params![normalized, uid, now(), k],
        )?;
        keys.push(k);
    }
    Settings::load(db)?.validate(db, cfg)?;
    Audit {
        actor: Some(uid),
        ip: &call.ip,
    }
    .log(
        db,
        "settings.update",
        "system_settings",
        None,
        "系统配置已更新",
        json!({"keys":keys}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn sso_urls_respect_transport_policy() {
        for value in [
            "http://login.example/oidc",
            "http://localhost:8080",
            "http://[::1]:8000/auth",
            "https://login.example/oidc",
        ] {
            assert!(validate_url(value, "SSO", false).is_ok());
            assert_eq!(
                validate_url(value, "SSO", true).is_ok(),
                !value.starts_with("http://login.")
            );
        }
        for value in [
            "file:///tmp/file",
            "https://user:pass@login.example/",
            "/api",
            "javascript:login",
            "http://",
        ] {
            assert!(validate_url(value, "SSO", false).is_err());
        }
    }
}
