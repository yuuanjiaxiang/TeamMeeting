//! Database connections and helpers shared by the HTTP and offline commands.
use crate::{err, Error, Result};
use chrono::{Local, NaiveDate};
use rusqlite::{params, types::ValueRef, Connection, OpenFlags, OptionalExtension, Params};
use serde_json::{json, Value};
use std::{
    env,
    path::{Path, PathBuf},
    time::Duration,
};

pub fn now() -> String {
    Local::now().format("%Y-%m-%dT%H:%M:%S").to_string()
}
pub fn today() -> NaiveDate {
    Local::now().date_naive()
}
pub fn flag(key: &str) -> bool {
    matches!(
        env::var(key)
            .unwrap_or_default()
            .trim()
            .to_lowercase()
            .as_str(),
        "1" | "yes" | "true" | "on"
    )
}
pub fn number(key: &str, default: usize, min: usize, max: usize) -> usize {
    env::var(key)
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(default)
        .clamp(min, max)
}
fn path(key: &str, default: PathBuf) -> PathBuf {
    env::var_os(key)
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
        .unwrap_or(default)
}

pub struct Config {
    pub ha: crate::ha::Guards,
    pub root: PathBuf,
    pub database: PathBuf,
    pub backups: PathBuf,
    pub environment: String,
    pub release: String,
    pub trusted: bool,
    pub secure: bool,
    pub busy: Duration,
}
impl Config {
    pub fn new(root: PathBuf) -> Self {
        let data = path("TEAM_LOOP_DATA_DIR", root.join("data"));
        Self {
            ha: None,
            database: path("TEAM_LOOP_DB_PATH", data.join("weekly_team.db")),
            backups: path("TEAM_LOOP_BACKUP_DIR", data.join("backups")),
            root,
            environment: env::var("TEAM_LOOP_ENV").unwrap_or_else(|_| "development".into()),
            release: env::var("TEAM_LOOP_RELEASE").unwrap_or_else(|_| "local".into()),
            trusted: flag("TEAM_LOOP_TRUST_PROXY"),
            secure: flag("TEAM_LOOP_REQUIRE_HTTPS"),
            busy: Duration::from_millis(number(
                "TEAM_LOOP_SQLITE_BUSY_TIMEOUT_MS",
                15000,
                1000,
                120000,
            ) as u64),
        }
    }
    pub fn connect(&self) -> Result<Connection> {
        // Never silently recreate a missing live database during a request.
        let db = open(&self.database, false)?;
        db.busy_timeout(self.busy)?;
        db.execute_batch("PRAGMA foreign_keys=ON; PRAGMA mmap_size=67108864;")?;
        db.pragma_update(
            None,
            "synchronous",
            if self.ha.is_some() { "FULL" } else { "NORMAL" },
        )?;
        Ok(db)
    }
}
pub fn open(path: &Path, readonly: bool) -> Result<Connection> {
    let flags = if readonly {
        OpenFlags::SQLITE_OPEN_READ_ONLY
    } else {
        OpenFlags::SQLITE_OPEN_READ_WRITE
    };
    Ok(Connection::open_with_flags(
        path,
        flags | OpenFlags::SQLITE_OPEN_NO_MUTEX | OpenFlags::SQLITE_OPEN_NOFOLLOW,
    )?)
}
pub fn rows(db: &Connection, sql: &str, args: impl Params) -> Result<Vec<Value>> {
    let mut stmt = db.prepare_cached(sql)?;
    let columns: Vec<_> = stmt.column_names().into_iter().map(str::to_owned).collect();
    let mut res = stmt.query(args)?;
    let mut items = Vec::new();
    while let Some(row) = res.next()? {
        let mut object = serde_json::Map::new();
        for (i, k) in columns.iter().enumerate() {
            let v = match row.get_ref(i)? {
                ValueRef::Integer(n) => n.into(),
                ValueRef::Real(x) => x.into(),
                ValueRef::Null => Value::Null,
                ValueRef::Text(s) => String::from_utf8_lossy(s).into_owned().into(),
                ValueRef::Blob(_) => return err(500, "请使用独立的二进制下载接口"),
            };
            object.insert(k.clone(), v);
        }
        items.push(Value::Object(object));
    }
    Ok(items)
}
pub fn one(db: &Connection, sql: &str, args: impl Params) -> Result<Option<Value>> {
    Ok(rows(db, sql, args)?.into_iter().next())
}
pub fn count(db: &Connection, sql: &str, args: impl Params) -> Result<i64> {
    Ok(db.query_row(sql, args, |r| r.get(0))?)
}
pub fn setting(db: &Connection, key: &str, default: &str) -> Result<String> {
    Ok(db
        .query_row(
            "SELECT value FROM system_settings WHERE key=?",
            [key],
            |r| r.get(0),
        )
        .optional()?
        .unwrap_or_else(|| default.into()))
}
pub fn limit(db: &Connection, key: &str, default: i64, min: i64, max: i64) -> Result<i64> {
    Ok(setting(db, key, "")?
        .parse::<i64>()
        .unwrap_or(default)
        .clamp(min, max))
}
pub struct Audit<'a> {
    pub actor: Option<i64>,
    pub ip: &'a str,
}
impl Audit<'_> {
    pub fn log(
        &self,
        db: &Connection,
        action: &str,
        kind: &str,
        id: impl Into<Option<i64>>,
        summary: &str,
        metadata: Value,
    ) -> Result<()> {
        db.execute("INSERT INTO audit_logs(user_id,action,entity_type,entity_id,summary,metadata,ip_address,created_at) VALUES(?,?,?,?,?,?,?,?)",
            params![self.actor,action,kind,id.into(),summary,metadata.to_string(),self.ip,now()])?;
        Ok(())
    }
}
pub fn text(v: &Value) -> &str {
    v.as_str().unwrap_or("").trim()
}
pub fn integer(v: &Value) -> Option<i64> {
    v.as_i64().or_else(|| text(v).parse().ok())
}
pub fn parse(v: &Value) -> Value {
    serde_json::from_str(text(v)).unwrap_or(Value::Null)
}
pub fn decode_fields(items: &mut [Value], keys: &[&str]) {
    for item in items {
        for k in keys {
            let v = parse(&item[k]);
            item[k] = if v.is_array() { v } else { json!([]) };
        }
    }
}
pub fn date(v: &str) -> Result<NaiveDate> {
    v.parse::<NaiveDate>()
        .ok()
        .filter(|d| d.to_string() == v && v.len() == 10 && !v.starts_with("0000"))
        .ok_or_else(|| Error::bad("日期格式不正确"))
}
pub fn time_valid(v: &str) -> bool {
    v.is_empty()
        || (v.len() == 5
            && chrono::NaiveTime::parse_from_str(v, "%H:%M")
                .is_ok_and(|t| t.format("%H:%M").to_string() == v))
}
