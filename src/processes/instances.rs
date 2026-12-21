use super::*;

pub(super) fn list(ctx: &Ctx, status: &str, scope: &str) -> Result<Value> {
    let uid = ctx.a.uid()?;
    let mine = ctx.a.user["role"] != "admin" || !matches!(scope, "team" | "all");
    let mut list=rows(ctx.db,"SELECT p.*,t.name AS template_name,u.display_name AS owner_name,c.display_name AS created_by_name,o.name AS org_unit_name
        FROM process_instances p LEFT JOIN process_templates t ON t.id=p.template_id JOIN users u ON u.id=p.owner_id
        JOIN users c ON c.id=p.created_by JOIN org_units o ON o.id=p.org_unit_id
        WHERE p.active=1 AND p.org_unit_id IN (SELECT value FROM json_each(?1)) AND (?2 IS NULL OR p.owner_id=?2)
        AND (?3='all' OR p.status=?3) ORDER BY p.status='active' DESC,coalesce(p.due_date,'')='',p.due_date,p.updated_at DESC,p.id DESC",
        params![json!(ctx.org.visible),mine.then_some(uid),status])?;
    let ids = json!(list.iter().map(id).collect::<Vec<_>>());
    let mut items=group(rows(ctx.db,"SELECT i.*,u.display_name AS completed_by_name FROM process_instance_items i
        LEFT JOIN users u ON u.id=i.completed_by WHERE i.instance_id IN (SELECT value FROM json_each(?)) ORDER BY i.instance_id,i.sort_order,i.id",
        [ids])?,"instance_id");
    let today = today().to_string();
    for p in &mut list {
        let steps = items.remove(&id(p)).unwrap_or_default();
        let required = steps.iter().filter(|v| v["required"] == true).count();
        let completed = steps
            .iter()
            .filter(|v| v["required"] == true && v["completed"] == true)
            .count();
        p["checklist_total"] = json!(steps.len());
        p["checklist_completed"] = json!(steps.iter().filter(|v| v["completed"] == true).count());
        p["required_total"] = json!(required);
        p["required_completed"] = json!(completed);
        p["progress"] = json!(if required > 0 {
            (100. * completed as f64 / required as f64).round_ties_even() as i64
        } else {
            0
        });
        p["overdue"] = json!(
            p["status"] == "active"
                && !text(&p["due_date"]).is_empty()
                && text(&p["due_date"]) < today.as_str()
        );
        p["items"] = Value::Array(steps);
        p["can_edit"] = json!(ctx.a.user["role"] == "admin" || p["owner_id"] == uid);
    }
    Ok(json!({"instances":list}))
}
fn due(v: &Value) -> Result<Option<&str>> {
    let s = text(v);
    if s.is_empty() {
        return Ok(None);
    }
    date(s)?;
    Ok(Some(s))
}
pub(super) fn create(ctx: &Ctx) -> Result<Value> {
    let db = ctx.db;
    let uid = ctx.a.uid()?;
    let key = integer(&ctx.body["template_id"]).ok_or_else(|| Error::bad("请选择流程模板"))?;
    let template=one(db,"SELECT name FROM process_templates WHERE id=? AND active=1 AND org_unit_id IN (SELECT value FROM json_each(?))",
        params![key,scope(ctx)])?.ok_or_else(||Error(404,"流程模板不存在或无权访问".into()))?;
    let items = rows(
        db,
        "SELECT * FROM process_template_items WHERE template_id=? ORDER BY sort_order,id",
        [key],
    )?;
    if items.is_empty() {
        return err(400, "该模板没有可执行步骤");
    }
    let title = match text(&ctx.body["title"]) {
        "" => text(&template["name"]),
        v => v,
    };
    if title.chars().count() > 120 {
        return err(400, "个人流程名称不能超过 120 字");
    }
    let stamp = now();
    db.execute("INSERT INTO process_instances(template_id,org_unit_id,owner_id,title,status,due_date,started_at,active,version,created_by,created_at,updated_at)
        VALUES(?,?,?,?,'active',?,?,1,1,?,?,?)",params![key,ctx.a.user["org_unit_id"],uid,title,due(&ctx.body["due_date"])?,stamp,uid,stamp,stamp])?;
    let pid = db.last_insert_rowid();
    let mut copies = HashMap::new();
    for item in &items {
        let parent = integer(&item["parent_item_id"])
            .map(|k| {
                copies
                    .get(&k)
                    .copied()
                    .ok_or_else(|| Error::bad("模板步骤依赖不完整"))
            })
            .transpose()?;
        db.execute("INSERT INTO process_instance_items(instance_id,template_item_id,parent_item_id,title,description,required,sort_order,completed,version)
            VALUES(?,?,?,?,?,?,?,0,1)",params![pid,id(item),parent,text(&item["title"]),text(&item["description"]),item["required"],item["sort_order"]])?;
        copies.insert(id(item), db.last_insert_rowid());
    }
    ctx.audit().log(
        db,
        "process_instance.create",
        "process_instance",
        pid,
        "个人流程已创建",
        json!({"template_id":key,"title":title,"checklist_count":items.len()}),
    )?;
    let mut data = list(ctx, "active", "mine")?;
    data["message"] = json!("已根据模板生成个人流程");
    Ok(data)
}

fn accessible(ctx: &Ctx, pid: i64) -> Result<Value> {
    let instance = one(
        ctx.db,
        "SELECT * FROM process_instances WHERE id=? AND active=1",
        [pid],
    )?
    .ok_or_else(|| Error(404, "个人流程不存在".into()))?;
    let allowed = if ctx.a.user["role"] == "admin" {
        ctx.org
            .visible
            .contains(&integer(&instance["org_unit_id"]).unwrap_or_default())
    } else {
        instance["owner_id"] == ctx.a.uid()?
    };
    if !allowed {
        return err(404, "个人流程不存在或无权访问");
    }
    Ok(instance)
}
pub(super) fn change(ctx: &Ctx, key: i64) -> Result<Value> {
    let p = accessible(ctx, key)?;
    let b = &ctx.body;
    version(b, &p)?;
    let (action, msg, meta) = if ctx.call.method == "DELETE" {
        ctx.db.execute("UPDATE process_instances SET active=0,status='cancelled',updated_at=?,version=version+1 WHERE id=?",params![now(),key])?;
        (
            "process_instance.delete",
            "个人流程已取消",
            json!({"title":p["title"]}),
        )
    } else {
        let fields = ["title", "due_date"]
            .into_iter()
            .filter(|k| b.get(k).is_some())
            .collect::<Vec<_>>();
        if fields.is_empty() {
            return err(400, "没有可更新字段");
        }
        let title = text(b.get("title").unwrap_or(&p["title"]));
        if title.is_empty() || title.chars().count() > 120 {
            return err(400, "个人流程名称必填，最多 120 字");
        }
        let day = due(b.get("due_date").unwrap_or(&p["due_date"]))?;
        ctx.db.execute("UPDATE process_instances SET title=?,due_date=?,updated_at=?,version=version+1 WHERE id=?",params![title,day,now(),key])?;
        (
            "process_instance.update",
            "个人流程已更新",
            json!({"fields":fields}),
        )
    };
    ctx.audit()
        .log(ctx.db, action, "process_instance", key, msg, meta)?;
    Ok(json!({"message":msg}))
}

pub(super) fn check(ctx: &Ctx, key: i64) -> Result<Value> {
    let db = ctx.db;
    let completed = match &ctx.body["completed"] {
        v if v == true || v == 1 => true,
        v if v == false || v == 0 => false,
        _ => return err(400, "请指定步骤完成状态"),
    };
    let item = one(db, "SELECT * FROM process_instance_items WHERE id=?", [key])?
        .ok_or_else(|| Error(404, "流程步骤不存在".into()))?;
    let pid = integer(&item["instance_id"]).ok_or_else(Error::internal)?;
    accessible(ctx, pid)?;
    version(&ctx.body, &item)?;
    if completed && !item["parent_item_id"].is_null() && count(db,"SELECT count(*) FROM process_instance_items WHERE id=? AND instance_id=? AND completed=1",
        params![item["parent_item_id"],pid])?==0{return err(409,"请先完成该步骤的上一步")}
    let stamp = now();
    db.execute("UPDATE process_instance_items SET completed=?,completed_at=?,completed_by=?,version=version+1 WHERE id=?",
        params![completed,completed.then_some(&stamp),completed.then_some(ctx.a.uid()?),key])?;
    if !completed {
        db.execute("WITH RECURSIVE subtree(id) AS (
            SELECT id FROM process_instance_items WHERE parent_item_id=?1 AND instance_id=?2
            UNION SELECT i.id FROM process_instance_items i JOIN subtree p ON i.parent_item_id=p.id WHERE i.instance_id=?2
        ) UPDATE process_instance_items SET completed=0,completed_at=NULL,completed_by=NULL,version=version+1
        WHERE id IN subtree AND completed=1", [key,pid])?;
    }
    let reset = if completed { 0 } else { db.changes() };
    let done=count(db,"SELECT coalesce(min(completed),0) FROM process_instance_items WHERE instance_id=? AND required=1",[pid])?==1;
    let status = if done { "completed" } else { "active" };
    db.execute("UPDATE process_instances SET status=?,completed_at=?,updated_at=?,version=version+1 WHERE id=?",
        params![status,done.then_some(&stamp),stamp,pid])?;
    let mut result = json!({"instance_id":pid,"completed":completed,"instance_status":status,"reset_descendants":reset});
    ctx.audit().log(
        db,
        "process_checklist.update",
        "process_instance_item",
        key,
        "流程步骤已更新",
        result.clone(),
    )?;
    result["message"] = json!(if completed {
        "步骤已完成".into()
    } else if reset == 0 {
        "步骤已恢复为未完成".into()
    } else {
        format!("步骤已恢复，并同步撤销 {reset} 个后续步骤")
    });
    Ok(result)
}
