//! Do not conflate visibility, ownership, ancestors and coordination scope.
use crate::{db::*, err, Error, Result};
use rusqlite::Connection;
use serde_json::{json, Value};
use std::collections::HashMap;

pub struct Org {
    pub id: i64,
    pub selected: Value,
    pub accessible: Vec<Value>,
    pub read_teams: Vec<Value>,
    pub visible: Vec<i64>,
    pub ancestors: Vec<i64>,
    pub descendants: Vec<i64>,
}
pub fn id(v: &Value) -> i64 {
    v["id"].as_i64().unwrap_or_default()
}
fn path(unit: &Value) -> &str {
    text(&unit["path"])
}
fn below(unit: &Value, parent: &Value) -> bool {
    path(unit)
        .strip_prefix(path(parent))
        .is_some_and(|tail| tail.is_empty() || tail.starts_with('/'))
}
fn allowed(unit: &Value, owner: &Value) -> bool {
    match text(&owner["visibility_mode"]) {
        "all" => true,
        "subtree" => below(unit, owner),
        _ => id(unit) == id(owner),
    }
}
pub fn units(db: &Connection, all: bool) -> Result<Vec<Value>> {
    let units = rows(
        db,
        "SELECT o.*, p.name AS parent_name, t.name AS default_user_type_name,
       (SELECT COUNT(*) FROM users u WHERE u.org_unit_id=o.id AND u.active=1) AS user_count
       FROM org_units o LEFT JOIN org_units p ON p.id=o.parent_id
       LEFT JOIN user_types t ON t.key=o.default_user_type
       WHERE ? OR o.active=1 ORDER BY o.sort_order,o.name,o.id",
        [all],
    )?;
    let index: HashMap<_, _> = units.iter().enumerate().map(|(i, v)| (id(v), i)).collect();
    let mut branches = Vec::new();
    for unit in &units {
        let mut trail = Vec::new();
        let mut cursor = Some(unit);
        while let Some(u) = cursor {
            if trail.len() >= units.len() {
                return err(500, "团队树有循环引用");
            }
            trail.push(index[&id(u)]);
            cursor = u["parent_id"]
                .as_i64()
                .and_then(|p| index.get(&p))
                .map(|i| &units[*i]);
        }
        trail.reverse();
        branches.push(trail);
    }
    branches.sort();
    Ok(branches
        .iter()
        .map(|trail| {
            let mut unit = units[*trail.last().unwrap()].clone();
            let names = |key: &str| {
                trail
                    .iter()
                    .map(|i| text(&units[*i][key]))
                    .collect::<Vec<_>>()
            };
            let route = names("slug").join("/");
            unit["route"] = json!(format!("/org/{route}"));
            unit["path"] = json!(route);
            unit["label_path"] = json!(names("name").join(" / "));
            unit["depth"] = json!(trail.len() - 1);
            let mut groups = parse(&unit["sso_groups"]);
            if !groups.is_array() {
                groups = json!([]);
            }
            unit["sso_groups"] = groups;
            unit
        })
        .collect())
}
impl Org {
    pub fn load(db: &Connection, user: &Value, requested: &str) -> Result<Self> {
        let all = units(db, false)?;
        let root = all
            .iter()
            .find(|u| u["parent_id"].is_null())
            .ok_or_else(|| Error(403, "无有效团队".into()))?;
        let owner = all
            .iter()
            .find(|u| u["id"] == user["org_unit_id"])
            .unwrap_or(root);
        let accessible: Vec<_> = all
            .iter()
            .filter(|u| user["role"] == "admin" || allowed(u, owner))
            .cloned()
            .collect();
        let grants = crate::team_reads::granted(db,user)?;
        let guest_modules = if !user.is_null() && accessible.len() < all.len() {
            rows(db, "SELECT module_key FROM module_permissions WHERE user_type_key='guest'
                AND can_view=1 AND module_key NOT IN ('dashboard','users','system','team-maps')
                ORDER BY module_key!='members',module_key", [])?
                .into_iter().map(|m| m["module_key"].clone()).collect::<Vec<_>>()
        } else { Vec::new() };
        let mut read_teams = Vec::new();
        for unit in all.iter().filter(|u| !allowed(u,owner)) {
            let mut modules = guest_modules.clone();
            for grant in grants.iter().filter(|g| g["org_id"]==unit["id"]) {
                if !modules.contains(&grant["module"]) { modules.push(grant["module"].clone()); }
            }
            if !modules.is_empty() {
                read_teams.push(json!({"id":unit["id"],"parent_id":unit["parent_id"],"name":unit["name"],
                    "path":unit["path"],"route":unit["route"],"label_path":unit["label_path"],
                    "read_only":true,"guest_only":modules==guest_modules,"read_modules":modules}));
            }
        }
        let route = requested.trim().trim_matches('/').to_lowercase();
        let route = route.strip_prefix("org/").unwrap_or(&route);
        let selected = accessible
            .iter()
            .chain(read_teams.iter())
            .find(|u| path(u).eq_ignore_ascii_case(route))
            .unwrap_or(owner)
            .clone();
        let visible = if selected["read_only"] == true { vec![id(&selected)] } else { accessible
            .iter()
            .filter(|u| allowed(u, &selected))
            .map(id)
            .collect() };
        let ancestors = all
            .iter()
            .rev()
            .filter(|u| below(&selected, u))
            .map(id)
            .collect();
        let descendants = accessible
            .iter()
            .filter(|u| below(u, &selected))
            .map(id)
            .collect();
        Ok(Self {
            id: id(&selected),
            selected,
            accessible,
            read_teams,
            visible,
            ancestors,
            descendants,
        })
    }
    pub fn payload(&self) -> Value {
        json!({"selected":self.selected,"accessible":self.accessible,"read_teams":self.read_teams})
    }
    pub fn require_path(&self, requested: &str) -> Result<()> {
        let v = requested.trim().trim_matches('/').to_lowercase();
        let v = v.strip_prefix("org/").unwrap_or(&v);
        if !v.is_empty() && !path(&self.selected).eq_ignore_ascii_case(v) {
            return err(403, "无权访问该团队");
        }
        Ok(())
    }
    pub fn users(&self, db: &Connection, scope: &str) -> Result<Vec<Value>> {
        let (ids, extra, sort) = match scope {
            "coordination" => (self.visible.clone(), "", "o.sort_order,o.name,"),
            "thanks" => (
                self.descendants.clone(),
                "AND coalesce(t.include_in_thanks,1)=1",
                "o.sort_order,o.name,",
            ),
            _ => (vec![self.id], "", ""),
        };
        rows(db,&format!("SELECT u.id,u.username,u.display_name,u.user_type,COALESCE(t.name,u.user_type) AS user_type_name,
            u.org_unit_id,o.name AS org_unit_name FROM users u LEFT JOIN user_types t ON t.key=u.user_type
            LEFT JOIN org_units o ON o.id=u.org_unit_id WHERE u.active=1 AND u.org_unit_id IN (SELECT value FROM json_each(?)) {extra}
            ORDER BY {sort}t.sort_order,u.display_name,u.id"),[json!(ids)])
    }
}
