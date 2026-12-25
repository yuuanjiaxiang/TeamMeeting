//! Bootstrap new installations atomically. Never seed a non-empty live database.
//! Only older schema revisions need the legacy data transformation routines.
use crate::{auth, backup, compat, db::*, err, Result};
use chrono::Local;
use rusqlite::{params, Connection};
use std::{
    collections::{BTreeMap, HashSet},
    fs,
    path::Path,
};
use tempfile::NamedTempFile;

const SCHEMA: &str = include_str!("schema.sql");

pub fn tables(db: &Connection) -> Result<Vec<String>> {
    let schema: BTreeMap<String, Vec<String>> =
        serde_json::from_str(include_str!("../team_loop/schema_columns.json")).expect("schema");
    let mut info = db.prepare(
        "SELECT name FROM pragma_table_info(?1)
        WHERE EXISTS (SELECT 1 FROM sqlite_schema WHERE name=?1 AND type='table')",
    )?;
    for (name, columns) in &schema {
        let fields: HashSet<String> = info
            .query_map([name], |r| r.get(0))?
            .collect::<rusqlite::Result<_>>()?;
        if fields.is_empty() {
            return err(
                400,
                format!("备份缺少数据表 {name}，请先在隔离副本中核对版本"),
            );
        }
        if let Some(missing) = columns.iter().find(|k| !fields.contains(*k)) {
            return err(400, format!("备份缺少字段 {name}.{missing}"));
        }
    }
    Ok(schema.into_keys().collect())
}

fn initialize(path: &Path) -> Result<()> {
    let parent = path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    fs::create_dir_all(parent)?;
    let file = NamedTempFile::new_in(parent)?;
    {
        let mut db = open(file.path(), false)?;
        db.execute_batch("PRAGMA foreign_keys=ON; PRAGMA synchronous=FULL;")?;
        let tx = db.transaction()?;
        tx.execute_batch(SCHEMA)?;
        for (name, pass) in [("admin", "admin123"), ("user", "user123")] {
            let (salt, hash) = auth::hash(pass)?;
            if tx.execute(
                "UPDATE users SET salt=?,password_hash=? WHERE username=?",
                params![salt, hash, name],
            )? != 1
            {
                return err(500, "初始账号配置异常");
            }
        }
        backup::inspect(&tx)?;
        tx.commit()?;
    }
    file.as_file().sync_all()?;
    file.persist_noclobber(path).map_err(|e| e.error)?;
    Ok(())
}

fn before_upgrade(cfg: &Config, db: &Connection) -> Result<()> {
    fs::create_dir_all(&cfg.backups)?;
    let temp = NamedTempFile::new_in(&cfg.backups)?;
    let name = format!(
        "weekly_team_before_upgrade_{}.db",
        Local::now().format("%Y%m%d_%H%M%S_%f")
    );
    {
        let mut dest = open(temp.path(), false)?;
        backup::copy(db, &mut dest)?;
        if dest.query_row("PRAGMA integrity_check", [], |row| row.get::<_, String>(0))? != "ok" {
            return err(500, "原始数据库完整性异常，已取消升级");
        }
    }
    temp.as_file().sync_all()?;
    temp.persist_noclobber(cfg.backups.join(&name))
        .map_err(|e| e.error)?;
    println!("升级前数据库快照 {name}");
    Ok(())
}

pub fn upgrade(cfg: &Config) -> Result<()> {
    if !cfg.database.try_exists()? {
        if cfg.ha.is_some() {
            return err(503, "主备模式下禁止初始化丢失的数据库");
        }
        initialize(&cfg.database)?;
    }
    let db = open(&cfg.database, false)?;
    db.busy_timeout(cfg.busy)?;
    if count(
        &db,
        "SELECT count(*) FROM sqlite_schema WHERE name='users' AND type='table'",
        [],
    )? != 1
        || count(&db, "SELECT count(*) FROM users", [])? == 0
    {
        return err(500, "已有数据库缺少账号数据，已停止启动，请检查文件与备份");
    }
    let needs_upgrade=match tables(&db) {
        Ok(_)=>count(&db,"SELECT count(*) FROM schema_migrations WHERE key IN ('team_scoped_meeting_topics_v1',
            'team_scoped_machines_v1','dynamic_user_types_v1','operation_permissions_v1','team_moments_permissions_v1')",[])?!=5,
        Err(crate::Error(400,_))=>true,
        Err(e)=>return Err(e),
    };
    if needs_upgrade {
        before_upgrade(cfg, &db)?;
        drop(db);
        compat::upgrade(cfg)?;
    }
    let db = cfg.connect()?;
    tables(&db)?;
    db.execute_batch("PRAGMA journal_mode=WAL; PRAGMA wal_autocheckpoint=1000;
        CREATE INDEX IF NOT EXISTS idx_team_posts_summary ON team_posts(org_unit_id,category,user_id,view_count,pinned,COALESCE(updated_at,created_at)) WHERE deleted_at IS NULL;")?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn new_database_has_all_tables_and_cannot_be_overwritten() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("team.db");
        initialize(&path).unwrap();
        let db = open(&path, true).unwrap();
        assert_eq!(backup::inspect(&db).unwrap()["users"], 2);
        assert_eq!(
            count(
                &db,
                "SELECT count(DISTINCT salt) FROM users WHERE length(password_hash)=64",
                []
            )
            .unwrap(),
            2
        );
        let original = fs::read(&path).unwrap();
        assert!(initialize(&path).is_err());
        assert_eq!(fs::read(&path).unwrap(), original);
    }
    #[test]
    fn empty_database_is_not_a_valid_snapshot() {
        let db = Connection::open_in_memory().unwrap();
        assert!(backup::inspect(&db).is_err());
    }
}
