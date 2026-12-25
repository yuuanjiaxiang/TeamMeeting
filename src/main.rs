//! Team Loop HTTP entry point. All SQLite and IPC work runs off the async threads.
mod accounts;
mod api;
mod archive;
mod assets;
mod atlas;
mod auth;
mod backup;
mod bootstrap;
mod compat;
mod db;
mod forum;
mod ha;
mod links;
mod meetings;
mod members;
mod moments;
mod morning;
mod org;
mod team_reads;
mod org_edit;
mod processes;
mod releases;
mod rules;
mod settings;
mod shifts;
mod thanks;
mod types;
mod utilities;

use axum::{
    body::{to_bytes, Bytes},
    extract::{ConnectInfo, Request, State},
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    Json, Router,
};
use db::{number, Config};
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    env,
    net::{IpAddr, SocketAddr},
    sync::{Arc, Mutex, RwLock},
    time::{Duration, Instant},
};
use tokio::{net::TcpListener, sync::Semaphore, task::spawn_blocking};

type Result<T> = std::result::Result<T, Error>;
#[derive(Debug)]
struct Error(u16, String);
fn err<T>(status: u16, msg: impl Into<String>) -> Result<T> {
    Err(Error(status, msg.into()))
}
impl Error {
    fn bad(msg: impl Into<String>) -> Self {
        Self(400, msg.into())
    }
    fn internal() -> Self {
        Self(500, "服务器内部错误".into())
    }
    fn busy() -> Self {
        Self(503, "服务繁忙，请稍后再试".into())
    }
}
impl From<std::io::Error> for Error {
    fn from(e: std::io::Error) -> Self {
        eprintln!("I/O: {e}");
        Self::internal()
    }
}
impl From<rusqlite::Error> for Error {
    fn from(e: rusqlite::Error) -> Self {
        use rusqlite::ErrorCode::*;
        eprintln!("SQLite: {e}");
        match e.sqlite_error_code() {
            Some(DatabaseBusy | DatabaseLocked) => Self::busy(),
            Some(ConstraintViolation) => Self(409, "记录冲突，请核对后重试".into()),
            _ => Self(500, "数据库操作失败".into()),
        }
    }
}
impl IntoResponse for Error {
    fn into_response(self) -> Response {
        let status = StatusCode::from_u16(self.0).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
        let mut r = (status, Json(json!({"error":self.1}))).into_response();
        if self.0 == 503 {
            r.headers_mut().insert("retry-after", "2".parse().unwrap());
        }
        r
    }
}
struct App {
    config: Config,
    workers: Arc<Semaphore>,
    legacy: compat::Pool,
    maintenance: RwLock<()>,
    snapshots: Mutex<()>,
}
struct Call {
    method: String,
    uri: String,
    path: String,
    query: HashMap<String, String>,
    headers: HeaderMap,
    ip: String,
    https: bool,
    raw: Bytes,
}
impl Call {
    fn header(&self, key: &str) -> &str {
        header(&self.headers, key)
    }
    fn q(&self, key: &str) -> &str {
        self.query.get(key).map_or("", String::as_str)
    }
    fn body(&self) -> Result<Value> {
        if self.raw.is_empty() {
            return Ok(json!({}));
        }
        serde_json::from_slice::<Value>(&self.raw)
            .ok()
            .filter(Value::is_object)
            .ok_or_else(|| Error::bad("请提交有效的 JSON 对象"))
    }
}
fn header<'a>(h: &'a HeaderMap, k: &str) -> &'a str {
    h.get(k).and_then(|v| v.to_str().ok()).unwrap_or("")
}

async fn http(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    req: Request,
) -> Response {
    let start = Instant::now();
    let path = req.uri().path().to_owned();
    let mut reply = match handle(app, peer, req).await {
        Ok(r) => r,
        Err(e) => e.into_response(),
    };
    let elapsed = start.elapsed().as_secs_f64() * 1000.;
    if elapsed >= 500. {
        eprintln!("slow_request path={path} elapsed_ms={elapsed:.1}");
    }
    let h = reply.headers_mut();
    h.insert(
        "server-timing",
        format!("app;dur={elapsed:.1}").parse().unwrap(),
    );
    h.entry("x-team-engine").or_insert("rust".parse().unwrap());
    h.insert("x-content-type-options", "nosniff".parse().unwrap());
    h.insert("referrer-policy", "same-origin".parse().unwrap());
    h.entry("cache-control")
        .or_insert("no-store".parse().unwrap());
    reply
}

async fn handle(app: Arc<App>, peer: SocketAddr, req: Request) -> Result<Response> {
    let slot = tokio::time::timeout(Duration::from_secs(2), app.workers.clone().acquire_owned())
        .await
        .map_err(|_| Error::busy())?
        .map_err(|_| Error::busy())?;
    let (parts, body) = req.into_parts();
    let path = parts.uri.path().to_string();
    let method = parts.method.to_string();
    if !matches!(
        method.as_str(),
        "POST" | "PATCH" | "DELETE" | "GET" | "HEAD"
    ) {
        return err(405, "不支持该方法");
    }
    if !path.starts_with("/api/") {
        if !matches!(method.as_str(), "GET" | "HEAD") {
            return err(405, "不支持该方法");
        }
        return spawn_blocking(move || {
            let _slot = slot;
            assets::serve(&app.config, &path, &parts.headers)
        })
        .await
        .map_err(|_| Error::internal())?;
    }
    if method == "HEAD" {
        return err(405, "不支持该方法");
    }
    if path.contains("//") || path.contains(';') || path.contains('\\') || path.ends_with('/') {
        return err(404, "接口不存在");
    }
    let headers = parts.headers;
    let trusted =
        app.config.trusted && matches!(peer.ip().to_string().as_str(), "127.0.0.1" | "::1");
    let first = |key| header(&headers, key).split(',').next().unwrap_or("").trim();
    let https = trusted && first("x-forwarded-proto").eq_ignore_ascii_case("https");
    if app.config.secure && !https && method != "GET" {
        return err(
            426,
            "登录和数据写入只允许通过 HTTPS 访问，请使用正式 HTTPS 域名",
        );
    }
    let ip = if trusted {
        first("x-forwarded-for")
            .parse::<IpAddr>()
            .unwrap_or(peer.ip())
    } else {
        peer.ip()
    }
    .to_string();
    let max = match path.split('/').nth(2) {
        Some("team-moments") => 44 * 1024 * 1024,
        Some("team-maps") => 32768,
        Some("releases") => 12 * 1024 * 1024,
        _ => 4 * 1024 * 1024,
    };
    let raw = tokio::time::timeout(Duration::from_secs(20), to_bytes(body, max))
        .await
        .map_err(|_| Error(408, "请求超时".into()))?
        .map_err(|_| Error(413, "请求过大".into()))?;
    let mut query = HashMap::new();
    for (key, v) in form_urlencoded::parse(parts.uri.query().unwrap_or("").as_bytes()) {
        if !v.is_empty() {
            query
                .entry(key.into_owned())
                .or_insert_with(|| v.into_owned());
        }
    }
    let uri = parts
        .uri
        .path_and_query()
        .map_or("", |p| p.as_str())
        .to_string();
    let call = Call {
        method,
        uri,
        path,
        query,
        headers,
        ip,
        https,
        raw,
    };
    spawn_blocking(move || {
        let _slot = slot;
        if call.path == "/api/backups/restore" && call.method == "POST" {
            let _guard = app.maintenance.try_write().map_err(|_| Error::busy())?;
            api::dispatch(&app, &call)
        } else {
            let _guard = app.maintenance.try_read().map_err(|_| Error::busy())?;
            api::dispatch(&app, &call)
        }
    })
    .await
    .map_err(|_| Error::internal())?
}

async fn shutdown() {
    #[cfg(unix)]
    {
        use tokio::signal::unix::{signal, SignalKind};
        let mut term = signal(SignalKind::terminate()).expect("SIGTERM");
        tokio::select! {_=term.recv()=>{},_=tokio::signal::ctrl_c()=>{}}
    }
    #[cfg(not(unix))]
    let _ = tokio::signal::ctrl_c().await;
}

async fn run() -> Result<()> {
    let mut host = "127.0.0.1".to_owned();
    let mut port = 8000u16;
    let mut migrate = false;
    let mut analyze = false;
    let mut args = env::args().skip(1);
    while let Some(key) = args.next() {
        match key.as_str() {
            "--host" => host = args.next().ok_or_else(|| Error::bad("缺少地址"))?,
            "--port" => {
                port = args
                    .next()
                    .and_then(|p| p.parse().ok())
                    .ok_or_else(|| Error::bad("端口无效"))?
            }
            "--migrate-only" => migrate = true,
            "--thanks-analysis" => analyze = true,
            "--help" | "-h" => {
                println!("team-loop [--host 127.0.0.1] [--port 8000] [--migrate-only | --thanks-analysis]");
                return Ok(());
            }
            _ => return err(400, format!("未知选项 {key}")),
        }
    }
    let root = env::current_dir()?;
    if !root.join("static/index.html").is_file() || !root.join("team_loop/compat.py").is_file() {
        return err(500, "请在 TeamMeeting 项目根目录运行");
    }
    let mut config = Config::new(root);
    config.ha = ha::acquire(&config, !analyze && !migrate)?;
    if config.ha.is_some() && host != "127.0.0.1" && host != "::1" {
        return err(400, "双机部署只允许本机反向代理访问");
    }
    if analyze {
        if migrate {
            return err(400, "定时分析不能同时执行迁移");
        }
        let n = thanks::insights::refresh(&mut config.connect()?, db::today())?;
        println!("Thank You 内容分析完成，更新 {n} 份 TOP3 月度及年度报告。");
        return Ok(());
    }
    bootstrap::upgrade(&config)?;
    if migrate {
        println!("数据库迁移完成 {}", config.database.display());
        return Ok(());
    }
    let n = number("TEAM_LOOP_HTTP_MAX_WORKERS", 64, 8, 256);
    let app = Arc::new(App {
        config,
        workers: Arc::new(Semaphore::new(n)),
        legacy: Default::default(),
        maintenance: RwLock::new(()),
        snapshots: Mutex::new(()),
    });
    app.legacy.start_sfds(&app.config);
    let listener = TcpListener::bind((host.as_str(), port)).await?;
    if app.config.environment != "gray" {
        let state = app.clone();
        tokio::spawn(async move {
            loop {
                let app = state.clone();
                let _ = spawn_blocking(move || {
                    if let Ok(_guard) = app.maintenance.try_read() {
                        if let Err(e) = backup::daily(&app) {
                            eprintln!("daily backup failed: {e:?}")
                        }
                    }
                })
                .await;
                tokio::time::sleep(Duration::from_secs(60)).await;
            }
        });
    }
    println!("Team Loop Rust listening on {}", listener.local_addr()?);
    let router = Router::new().fallback(http).with_state(app);
    axum::serve(
        listener,
        router.into_make_service_with_connect_info::<SocketAddr>(),
    )
    .with_graceful_shutdown(shutdown())
    .await?;
    Ok(())
}

#[tokio::main]
async fn main() -> std::process::ExitCode {
    match run().await {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("启动失败: {e:?}");
            std::process::ExitCode::FAILURE
        }
    }
}
