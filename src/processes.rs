//! Team-owned templates, administrator review and personal execution snapshots.
mod instances;
mod templates;
use crate::{api::Ctx, db::*, err, org::id, Error, Result};
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::HashMap;

fn version(body: &Value, row: &Value) -> Result<()> {
    let expected = &body["expected_version"];
    if !expected.is_null() && integer(expected) != integer(&row["version"]) {
        return err(409, "流程已更新，请刷新后重试");
    }
    Ok(())
}
fn scope(ctx: &Ctx) -> Value {
    json!(ctx
        .org
        .visible
        .iter()
        .chain(&ctx.org.ancestors)
        .collect::<Vec<_>>())
}

fn group(items: Vec<Value>, key: &str) -> HashMap<i64, Vec<Value>> {
    let mut groups = HashMap::<i64, Vec<Value>>::new();
    for mut item in items {
        for flag in ["required", "completed"] {
            if let Some(v) = item.get_mut(flag) {
                *v = json!(*v == 1);
            }
        }
        groups
            .entry(integer(&item[key]).unwrap_or_default())
            .or_default()
            .push(item);
    }
    groups
}

pub fn route(ctx: &Ctx, parts: &[&str]) -> Result<Value> {
    ctx.a.uid()?;
    let key = || {
        parts[1]
            .parse::<i64>()
            .map_err(|_| Error::bad("流程编号无效"))
    };
    match (ctx.call.method.as_str(), parts) {
        ("GET", ["process-templates"]) => templates::list(ctx, None),
        ("POST", ["process-templates"]) => templates::save(ctx, None),
        ("PATCH", ["process-templates", _]) => templates::save(ctx, Some(key()?)),
        ("DELETE", ["process-templates", _]) => templates::remove(ctx, key()?),
        ("GET", ["process-template-approvals"]) => templates::approvals(ctx),
        ("PATCH", ["process-template-approvals", _]) => templates::review(ctx, key()?),
        ("GET", ["process-instances"]) => instances::list(ctx, c_status(ctx), ctx.call.q("scope")),
        ("POST", ["process-instances"]) => instances::create(ctx),
        ("PATCH" | "DELETE", ["process-instances", _]) => instances::change(ctx, key()?),
        ("PATCH", ["process-instance-items", _]) => instances::check(ctx, key()?),
        _ => err(404, "流程接口不存在"),
    }
}
fn c_status<'a>(ctx: &'a Ctx) -> &'a str {
    match ctx.call.q("status") {
        s @ ("completed" | "all") => s,
        _ => "active",
    }
}
