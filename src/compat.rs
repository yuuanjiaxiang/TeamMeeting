//! Bounded pool of local domain workers. There is no shared port or second
//! HTTP stack. Never replay a failed call: its transaction may have committed.
use crate::{db::Config, err, Call, Error, Result};
use axum::{body::Body, response::Response};
use serde_json::json;
use std::{
    collections::HashMap,
    env,
    io::{BufRead, BufReader, Read, Write},
    process::{Child, ChildStdin, ChildStdout, Command, Stdio},
    sync::{
        atomic::{AtomicUsize, Ordering},
        Mutex,
    },
};

fn python(config: &Config) -> Command {
    let mut cmd = Command::new(env::var_os("TEAM_LOOP_PYTHON").unwrap_or_else(|| "python3".into()));
    cmd.current_dir(&config.root)
        .env("TEAM_LOOP_DB_PATH", &config.database)
        .env("TEAM_LOOP_BACKUP_DIR", &config.backups)
        .arg("-B");
    cmd
}

pub fn upgrade(config: &Config) -> Result<()> {
    if !python(config)
        .args(["server.py", "--migrate-only"])
        .status()?
        .success()
    {
        return err(500, "数据库升级失败");
    }
    Ok(())
}

#[derive(Default)]
pub struct Pool {
    workers: [Mutex<Option<Worker>>; 4],
    sync: Mutex<Option<Worker>>,
    next: AtomicUsize,
    generation: AtomicUsize,
}
impl Pool {
    // Only this process hosts the periodic timer. Interactive imports and SSO
    // never share its stdin or wait for a STAR network request.
    pub fn start_sfds(&self, cfg: &Config) {
        if env::var_os("TEAM_LOOP_SFDS_CONFIG").is_none_or(|s| s.is_empty()) { return; }
        if let Ok(mut slot) = self.sync.lock() {
            *slot = Worker::spawn_mode(cfg, true).map_err(|_| eprintln!("SFDS worker failed to start")).ok();
        }
    }

    pub fn offer_sfds(&self, cfg: &Config, call: &Call) {
        if env::var_os("TEAM_LOOP_SFDS_CONFIG").is_none_or(|s| s.is_empty()) { return; }
        let Ok(mut slot) = self.sync.try_lock() else { return };
        if slot.as_mut().is_none_or(|w| !matches!(w.child.try_wait(), Ok(None))) {
            *slot = Worker::spawn_mode(cfg, true).ok();
        }
        if let Some(worker) = slot.as_mut() {
            if worker.send(call, 0).is_err() {
                *slot = None;
                eprintln!("SFDS worker unavailable");
            }
        }
    }

    // Invalidate every worker's discovery/connection cache without interrupting
    // an in-flight request or replaying writes.
    pub fn invalidate_sso(&self) {
        self.generation.fetch_add(1, Ordering::Release);
    }

    pub fn call(&self, config: &Config, call: &Call) -> Result<Response> {
        let mut slot = match self.workers.iter().find_map(|s| s.try_lock().ok()) {
            Some(free) => free,
            None => {
                let index = self.next.fetch_add(1, Ordering::Relaxed) % self.workers.len();
                self.workers[index].lock().map_err(|_| Error::internal())?
            }
        };
        let mut worker = match slot.take() {
            Some(mut parked) => {
                if parked.child.try_wait()?.is_none() {
                    parked
                } else {
                    Worker::spawn(config)?
                }
            }
            None => Worker::spawn(config)?,
        };
        let result = worker.send(call, self.generation.load(Ordering::Acquire))?;
        *slot = Some(worker);
        Ok(result)
    }
}

struct Worker {
    child: Child,
    input: ChildStdin,
    output: BufReader<ChildStdout>,
}
impl Drop for Worker {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
impl Worker {
    fn spawn(config: &Config) -> Result<Self> {
        Self::spawn_mode(config, false)
    }
    fn spawn_mode(config: &Config, sync: bool) -> Result<Self> {
        let mut command = python(config);
        command.args(["-u", "-m", "team_loop.compat"]);
        if sync { command.arg("--sfds"); }
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let input = child.stdin.take().ok_or_else(Error::internal)?;
        let output = BufReader::new(child.stdout.take().ok_or_else(Error::internal)?);
        Ok(Self {
            child,
            input,
            output,
        })
    }
    fn send(&mut self, call: &Call, generation: usize) -> Result<Response> {
        let mut headers = HashMap::new();
        for key in [
            "cookie",
            "host",
            "user-agent",
            "x-team-org-path",
            "x-team-compact",
            "content-type",
        ] {
            if let Some(v) = call.headers.get(key) {
                headers.insert(key, v.to_str().map_err(|_| Error::bad("请求头无效"))?);
            }
        }
        writeln!(
            self.input,
            "{}",
            json!({"method":call.method,"uri":call.uri,"headers":headers,"ip":call.ip,
           "https":call.https,"size":call.raw.len(),"generation":generation})
        )?;
        self.input.write_all(&call.raw)?;
        self.input.flush()?;
        let mut meta = String::new();
        self.output.read_line(&mut meta)?;
        let (status, h, size): (u16, HashMap<String, String>, usize) = serde_json::from_str(&meta)
            .map_err(|_| Error(502, "兼容模块未返回结果，请先核对操作是否生效".into()))?;
        let mut reply = Response::builder()
            .status(status)
            .header("content-type", "application/json; charset=utf-8")
            .header("x-team-engine", "compat");
        for (key, val) in h {
            if matches!(key.to_ascii_lowercase().as_str(), "set-cookie" | "location") {
                reply = reply.header(key, val);
            }
        }
        let mut data = Vec::new();
        (&mut self.output)
            .take(size as u64)
            .read_to_end(&mut data)?;
        if data.len() != size {
            return err(502, "兼容模块响应中断");
        }
        reply.body(Body::from(data)).map_err(|_| Error::internal())
    }
}
