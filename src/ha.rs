//! Local admission for the optional Linux primary/standby deployment.
//! The shared lock spans the process lifetime, including startup and background jobs.
//! Cross-host fencing is external. A reboot deliberately invalidates write authority.
use crate::{db::Config, err, Result};
use std::{env, fs::File, path::PathBuf};

pub type Guards = Option<(File, Option<File>)>;

fn directory(cfg: &Config) -> Result<Option<PathBuf>> {
    let mut name = cfg.database.as_os_str().to_owned();
    name.push(".ha");
    let path = PathBuf::from(name);
    let required = match env::var_os("TEAM_LOOP_HA").as_deref().map(|s| s.to_str()) {
        None | Some(Some("0")) => false,
        Some(Some("1")) => true,
        _ => return err(503, "TEAM_LOOP_HA 必须为 0 或 1"),
    };
    if path.is_symlink() {
        return err(503, "主备路径不能使用符号链接");
    }
    if required || path.try_exists()? {
        if !path.is_dir() || cfg.database.is_symlink() || !cfg.database.is_file() {
            return err(503, "主备角色目录或数据库不可用，拒绝初始化");
        }
        return Ok(Some(path));
    }
    Ok(None)
}

#[cfg(target_os = "linux")]
pub fn acquire(cfg: &Config, listener: bool) -> Result<Guards> {
    use crate::Error;
    use rustix::fs::{flock, FlockOperation};
    use std::fs;
    let Some(path) = directory(cfg)? else {
        return Ok(None);
    };
    let lock = |name, operation| {
        let file = File::open(path.join(name))?;
        flock(&file, operation).map_err(|_| Error(503, "主备切换中或已有实例运行".into()))?;
        Ok::<_, Error>(file)
    };
    let guard = lock("writer.lock", FlockOperation::NonBlockingLockShared)?;
    let role = fs::read_to_string(path.join("role"))?;
    let boot = fs::read_to_string("/proc/sys/kernel/random/boot_id")?;
    let node: serde_json::Value = serde_json::from_slice(&fs::read(path.join("node.json"))?)
        .map_err(|_| Error(503, "主备配置损坏".into()))?;
    if role.trim() != format!("primary {}", boot.trim())
        || node["database"].as_str() != cfg.database.canonicalize()?.to_str()
    {
        return err(503, "仅已接管且本次开机已授权的主节点允许写入");
    }
    let instance = if listener {
        Some(lock(
            "listener.lock",
            FlockOperation::NonBlockingLockExclusive,
        )?)
    } else {
        None
    };
    Ok(Some((guard, instance)))
}

#[cfg(not(target_os = "linux"))]
pub fn acquire(cfg: &Config, _: bool) -> Result<Guards> {
    if directory(cfg)?.is_some() {
        return err(503, "双机模式仅支持 Linux");
    }
    Ok(None)
}
