use crate::{db::Config, err, header, Error, Result};
use axum::{body::Body, http::HeaderMap, response::Response};
use flate2::{write::GzEncoder, Compression};
use std::{fs, io::Write, time::UNIX_EPOCH};

pub fn serve(config: &Config, path: &str, h: &HeaderMap) -> Result<Response> {
    let root = config.root.join("static").canonicalize()?;
    let relative = if path == "/" || path.starts_with("/org/") {
        "index.html"
    } else {
        path.trim_start_matches('/')
    };
    let file = root
        .join(relative)
        .canonicalize()
        .map_err(|_| Error(404, "文件不存在".into()))?;
    if !file.starts_with(root) {
        return err(403, "禁止访问该路径");
    }
    let meta = file.metadata()?;
    if !meta.is_file() {
        return err(404, "文件不存在");
    }
    let mime = mime_guess::from_path(&file).first_or_octet_stream();
    let gzip = meta.len() > 1024
        && (mime.type_() == "text"
            || matches!(
                mime.essence_str(),
                "application/javascript" | "application/json" | "image/svg+xml"
            ))
        && header(h, "accept-encoding").split(',').any(|v| {
            let mut parts = v.trim().split(';');
            parts.next() == Some("gzip")
                && parts.all(|p| {
                    p.trim()
                        .strip_prefix("q=")
                        .and_then(|s| s.parse::<f32>().ok())
                        .unwrap_or(1.)
                        > 0.
                })
        });
    let modified = meta
        .modified()?
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let etag = format!("W/\"{modified:x}-{:x}-{}\"", meta.len(), gzip as u8);
    let mut builder = Response::builder()
        .header("etag", &etag)
        .header("cache-control", "no-cache, must-revalidate")
        .header("vary", "Accept-Encoding")
        .header("content-type", mime.as_ref());
    if gzip {
        builder = builder.header("content-encoding", "gzip");
    }
    if header(h, "if-none-match") == etag {
        return builder
            .status(304)
            .body(Body::empty())
            .map_err(|_| Error::internal());
    }
    let mut data = fs::read(file)?;
    if gzip {
        let mut enc = GzEncoder::new(Vec::new(), Compression::fast());
        enc.write_all(&data)?;
        data = enc.finish()?;
    }
    builder.body(data.into()).map_err(|_| Error::internal())
}
