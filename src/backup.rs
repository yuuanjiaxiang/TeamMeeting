//! Snapshots are created with the SQLite online backup API. Restore validates
//! a private copy and holds the server's exclusive request gate until commit.
use crate::{auth::Actor, db::*, err, App, Call, Error, Result};
use axum::{
    body::Body,
    response::{IntoResponse, Response},
    Json,
};
use chrono::{Duration as Days, Local};
use rusqlite::{
    backup::{Backup, StepResult},
    params, Connection,
};
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
    time::{Duration, Instant},
};
use tempfile::NamedTempFile;
use tokio_util::io::ReaderStream;

pub fn copy(source: &Connection, dest: &mut Connection) -> Result<()> {
    let start = Instant::now();
    let task = Backup::new(source, dest)?;
    loop {
        match task.step(1024)? {
            StepResult::Done => return Ok(()),
            StepResult::More => {}
            StepResult::Busy | StepResult::Locked => std::thread::sleep(Duration::from_millis(40)),
            _ => return err(500, "备份中断"),
        }
        if start.elapsed() > Duration::from_secs(300) {
            return err(503, "数据库快照超时");
        }
    }
}
pub fn inspect(db: &Connection) -> Result<Value> {
    let result: String = db.query_row("PRAGMA integrity_check", [], |r| r.get(0))?;
    if result != "ok" {
        return err(400, "数据库完整性检查失败");
    }
    let mut counts = json!({});
    for name in crate::bootstrap::tables(db)? {
        counts[&name] = json!(count(db, &format!("SELECT count(*) FROM \"{name}\""), [])?);
    }
    if db.prepare("PRAGMA foreign_key_check")?.exists([])? {
        return err(400, "备份存在失效的外键关联");
    }
    if count(db,"SELECT count(*) FROM atlas_authority a JOIN users u ON a.user_id=u.id WHERE a.singleton=1 AND u.active=1 AND u.role='admin'",[])?!=1{
        return err(400,"备份缺少有效根管理员")
    }
    Ok(counts)
}
fn checked_path(cfg: &Config, name: &str) -> Result<PathBuf> {
    if !name.ends_with(".db")
        || name.contains(['/', '\\', '"', '\0', '\n', '\r'])
        || name.starts_with('.')
    {
        return err(400, "备份文件名不合法");
    }
    let path = cfg.backups.join(name);
    if path.is_symlink()
        || !path.is_file()
        || path.canonicalize()? == cfg.database.canonicalize()?
    {
        return err(404, "未找到独立备份文件");
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let candidate = path.metadata()?;
        let live = cfg.database.metadata()?;
        if candidate.dev() == live.dev() && candidate.ino() == live.ino() {
            return err(404, "未找到独立备份文件");
        }
    }
    Ok(path)
}
fn list(cfg: &Config, db: &Connection) -> Result<Vec<Value>> {
    let mut result = Vec::new();
    if !cfg.backups.exists() {
        return Ok(result);
    }
    let mut known=rows(db,"SELECT b.*,u.display_name AS creator FROM backups b LEFT JOIN users u ON u.id=b.created_by",[])?
        .into_iter().map(|v|(text(&v["filename"]).to_owned(),v)).collect::<BTreeMap<_,_>>();
    for entry in fs::read_dir(&cfg.backups)? {
        let entry = entry?;
        let name = entry.file_name().to_string_lossy().into_owned();
        if checked_path(cfg, &name).is_err() {
            continue;
        }
        let m = entry.metadata()?;
        let created = chrono::DateTime::<Local>::from(m.modified()?)
            .format("%Y-%m-%dT%H:%M:%S")
            .to_string();
        let mut row=known.remove(&name).unwrap_or_else(||json!({"id":null,"filename":name,"kind":if name.starts_with("weekly_team_auto_"){"auto"}else{"manual"},
            "created_at":created,"creator":"","verify_status":"","verified_at":"","verify_message":"","restored_at":"","restore_message":""}));
        row["size_bytes"] = json!(m.len());
        result.push(row);
    }
    result.sort_by(|a, b| {
        text(&b["created_at"])
            .cmp(text(&a["created_at"]))
            .then_with(|| text(&b["filename"]).cmp(text(&a["filename"])))
    });
    Ok(result)
}
fn snapshot(cfg: &Config, db: &Connection, actor: Option<i64>, kind: &str) -> Result<Value> {
    fs::create_dir_all(&cfg.backups)?;
    let temp = NamedTempFile::new_in(&cfg.backups)?;
    let name = format!(
        "weekly_team_{kind}_{}.db",
        Local::now().format("%Y%m%d_%H%M%S_%f")
    );
    {
        let mut target = open(temp.path(), false)?;
        copy(db, &mut target)?;
        inspect(&target)?;
    }
    temp.as_file().sync_all()?;
    let file = temp
        .persist_noclobber(cfg.backups.join(&name))
        .map_err(|e| e.error)?;
    let size = file.metadata()?.len();
    let tx = db.unchecked_transaction()?;
    tx.execute("INSERT INTO backups(filename,size_bytes,kind,created_by,created_at,verify_status,verified_at,verify_message)
        VALUES(?,?,?,?,?,'ok',?,'完整性、表结构和外键校验通过')",params![name,size,kind,actor,now(),now()])?;
    let info = json!({"filename":name,"size_bytes":size,"kind":kind});
    Audit { actor, ip: "" }.log(
        &tx,
        "backup.create",
        "backup",
        tx.last_insert_rowid(),
        "数据库备份已生成",
        info.clone(),
    )?;
    tx.commit()?;
    Ok(info)
}
pub fn daily(app: &App) -> Result<()> {
    let cfg = &app.config;
    let _guard = app.snapshots.lock().map_err(|_| Error::internal())?;
    let db = cfg.connect()?;
    if setting(&db, "backup_auto_enabled", "1")? == "0" {
        return Ok(());
    }
    let prefix = format!("weekly_team_auto_{}_*", Local::now().format("%Y%m%d"));
    for r in rows(&db,"SELECT filename,size_bytes FROM backups WHERE kind='auto' AND filename GLOB ? AND verify_status='ok'",[prefix])?{
        if let Ok(path)=checked_path(cfg,text(&r["filename"])){
            if r["size_bytes"]==path.metadata()?.len() && path.metadata()?.len()>0{return Ok(())}
        }
    }
    snapshot(cfg, &db, None, "auto")?;
    let days = limit(&db, "backup_retention_days", 30, 0, 3650)?;
    if days > 0 {
        let cutoff = (Local::now() - Days::days(days))
            .format("%Y-%m-%dT%H:%M:%S")
            .to_string();
        for row in rows(&db,"SELECT filename FROM backups WHERE kind='auto' AND created_at<? AND filename GLOB 'weekly_team_auto_*.db'",[cutoff])?{
            let name=text(&row["filename"]);
            if let Ok(p)=checked_path(cfg,name){fs::remove_file(p)?;}
            db.execute("DELETE FROM backups WHERE filename=?",[name])?;
        }
    }
    Ok(())
}
fn verify(
    db: &Connection,
    path: &Path,
    name: &str,
    actor: i64,
    ip: &str,
) -> Result<(bool, String, Value)> {
    let result = open(path, true).and_then(|s| inspect(&s));
    let (ok, msg, counts) = match result {
        Ok(v) => (true, "完整性、表结构和外键校验通过".to_string(), v),
        Err(e) => (false, e.1, json!({})),
    };
    let kind = if name.starts_with("weekly_team_auto_") {
        "auto"
    } else {
        "manual"
    };
    db.execute("INSERT INTO backups(filename,size_bytes,kind,created_at,verify_status,verified_at,verify_message)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(filename) DO UPDATE SET size_bytes=excluded.size_bytes,
        verify_status=excluded.verify_status,verified_at=excluded.verified_at,verify_message=excluded.verify_message",
        params![name,path.metadata()?.len(),kind,now(),if ok{"ok"}else{"failed"},now(),msg])?;
    Audit {
        actor: Some(actor),
        ip,
    }
    .log(
        db,
        "backup.verify",
        "backup",
        None,
        if ok {
            "备份校验通过"
        } else {
            "备份校验失败"
        },
        json!({"filename":name,"message":msg,"counts":counts}),
    )?;
    Ok((ok, msg, counts))
}
fn restore(
    cfg: &Config,
    db: &mut Connection,
    path: &Path,
    name: &str,
    uid: i64,
    ip: &str,
) -> Result<Value> {
    // Prepare all mutations on a scratch database. No pruning, seeding or
    // opening a potentially missing file with CREATE allowed during restore.
    let scratch = NamedTempFile::new_in(&cfg.backups)?;
    let mut staged = open(scratch.path(), false)?;
    copy(&open(path, true)?, &mut staged)?;
    inspect(&staged)?;
    if count(
        &staged,
        "SELECT count(*) FROM atlas_authority WHERE singleton=1 AND user_id=?",
        [uid],
    )? != 1
    {
        return err(400, "备份的根管理员与当前账号不一致");
    }
    let pre = snapshot(cfg, db, Some(uid), "manual")?;
    let msg = format!(
        "已恢复到备份 {name}，恢复前备份为 {}",
        text(&pre["filename"])
    );
    let stamp = now();
    let tx = staged.transaction()?;
    tx.execute(
        "UPDATE auth_sessions SET revoked_at=? WHERE revoked_at IS NULL",
        [&stamp],
    )?;
    tx.execute("DELETE FROM sso_login_states", [])?;
    tx.execute(
        "INSERT OR IGNORE INTO backups(filename,size_bytes,kind,created_at) VALUES(?,?,?,?)",
        params![
            name,
            path.metadata()?.len(),
            if name.starts_with("weekly_team_auto_") {
                "auto"
            } else {
                "manual"
            },
            stamp
        ],
    )?;
    tx.execute("UPDATE backups SET restored_at=?,restored_by=?,restore_message=?,verify_status='ok',verified_at=? WHERE filename=?",
        params![stamp,uid,msg,stamp,name])?;
    Audit {
        actor: Some(uid),
        ip,
    }
    .log(
        &tx,
        "backup.restore",
        "backup",
        None,
        "数据库已恢复",
        json!({"filename":name,"pre_restore":pre["filename"]}),
    )?;
    tx.commit()?;
    inspect(&staged)?;
    // SQLite commits the copy as one transaction or leaves the destination unchanged.
    copy(&staged, db)?;
    Ok(json!({"message":msg,"pre_restore":pre,"backups":list(cfg,db)?}))
}
pub fn route(app: &App, db: &mut Connection, c: &Call, a: &Actor) -> Result<Response> {
    let uid = a.admin()?;
    let cfg = &app.config;
    let _guard = app.snapshots.lock().map_err(|_| Error::internal())?;
    let result = match (c.method.as_str(), c.path.as_str()) {
        ("GET", "/api/backups") => json!({"backups":list(cfg,db)?}),
        ("POST", "/api/backups") => {
            let info = snapshot(cfg, db, Some(uid), "manual")?;
            json!({"message":"备份已创建","backup":info,"backups":list(cfg,db)?})
        }
        ("GET", "/api/backups/download") => {
            a.root(db)?;
            let name = c.q("file");
            let file = fs::File::open(checked_path(cfg, name)?)?;
            let size = file.metadata()?.len();
            let stream = ReaderStream::new(tokio::fs::File::from_std(file));
            return Response::builder()
                .header("content-type", "application/octet-stream")
                .header("content-length", size)
                .header(
                    "content-disposition",
                    format!("attachment; filename=\"{name}\""),
                )
                .body(Body::from_stream(stream))
                .map_err(|_| Error::bad("备份文件名不合法"));
        }
        ("POST", "/api/backups/verify" | "/api/backups/restore") => {
            let restoring = c.path.ends_with("/restore");
            if restoring {
                a.root(db)?;
            }
            let b = c.body()?;
            let name = text(&b["filename"]);
            let path = checked_path(cfg, name)?;
            let (ok, message, counts) = verify(db, &path, name, uid, &c.ip)?;
            if restoring {
                if !ok {
                    return err(400, format!("备份校验未通过，已取消恢复。{message}"));
                }
                let restored = restore(cfg, db, &path, name, uid, &c.ip)?;
                app.legacy.invalidate_sso();
                restored
            } else {
                json!({"ok":ok,"message":message,"counts":counts,"backups":list(cfg,db)?})
            }
        }
        _ => return err(404, "接口不存在"),
    };
    Ok(Json(result).into_response())
}
