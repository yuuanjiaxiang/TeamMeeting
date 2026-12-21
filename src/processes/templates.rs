use super::*;

fn normalize(raw: &Value) -> Result<Vec<Value>> {
    let input = raw
        .as_array()
        .filter(|a| (1..=60).contains(&a.len()))
        .ok_or_else(|| Error::bad("流程模板需包含 1 至 60 个步骤"))?;
    let mut seen = HashMap::new();
    let mut items = Vec::new();
    for (i, v) in input.iter().enumerate() {
        let n = i + 1;
        let title = text(&v["title"]);
        let description = text(&v["description"]);
        let key = v["key"]
            .as_str()
            .map(|s| s.trim().to_owned())
            .unwrap_or_else(|| format!("step-{n}"));
        let parent = text(&v["parent_key"]);
        let required = v["required"] != false && v["required"] != 0;
        if title.is_empty() || title.chars().count() > 120 || description.chars().count() > 500 {
            return err(
                400,
                format!("第 {n} 步需填写标题，标题最多 120 字，说明最多 500 字"),
            );
        }
        if key.is_empty() || key.chars().count() > 64 || seen.contains_key(&key) {
            return err(400, "步骤标识无效或重复");
        }
        if !parent.is_empty() {
            match seen.get(parent) {
                None => return err(400, "上一步必须位于当前步骤之前"),
                Some(false) if required => return err(400, "必做步骤不能依赖可选步骤"),
                _ => (),
            }
        }
        items.push(
            json!({"key":key,"parent_key":(!parent.is_empty()).then_some(parent),"title":title,
            "description":description,"required":required,"sort_order":n}),
        );
        seen.insert(key, required);
    }
    if !seen.values().any(|v| *v) {
        return err(400, "流程模板至少需要一个必做步骤");
    }
    Ok(items)
}

fn replace(ctx: &Ctx, tid: i64, items: &[Value]) -> Result<()> {
    ctx.db.execute(
        "DELETE FROM process_template_items WHERE template_id=?",
        [tid],
    )?;
    let mut ids = HashMap::new();
    for item in items {
        let parent = ids.get(text(&item["parent_key"])).copied();
        ctx.db.execute("INSERT INTO process_template_items(template_id,parent_item_id,title,description,required,sort_order)
            VALUES(?,?,?,?,?,?)",params![tid,parent,text(&item["title"]),text(&item["description"]),item["required"]==true,item["sort_order"]])?;
        ids.insert(text(&item["key"]), ctx.db.last_insert_rowid());
    }
    Ok(())
}
fn payload(items: &[Value]) -> Vec<Value> {
    items.iter().map(|v|json!({"key":format!("item-{}",id(v)),
        "parent_key":integer(&v["parent_item_id"]).map(|n|format!("item-{n}")),
        "title":v["title"],"description":text(&v["description"]),"required":v["required"]==1||v["required"]==true,"sort_order":v["sort_order"]})).collect()
}
fn steps(ctx: &Ctx, ids: &Value) -> Result<HashMap<i64, Vec<Value>>> {
    Ok(group(rows(ctx.db,"SELECT * FROM process_template_items WHERE template_id IN (SELECT value FROM json_each(?))
        ORDER BY template_id,sort_order,id",[ids])?,"template_id"))
}

pub(super) fn list(ctx: &Ctx, msg: Option<&str>) -> Result<Value> {
    let mut list=rows(ctx.db,"SELECT t.*,o.name AS org_unit_name,u.display_name AS created_by_name,
        (SELECT count(*) FROM process_instances p WHERE p.template_id=t.id AND p.active=1) AS instance_count
        FROM process_templates t JOIN org_units o ON o.id=t.org_unit_id JOIN users u ON u.id=t.created_by
        WHERE t.active=1 AND t.org_unit_id IN (SELECT value FROM json_each(?))
        ORDER BY t.org_unit_id=? DESC,t.updated_at DESC,t.id DESC",params![scope(ctx),ctx.org.id])?;
    let ids = json!(list.iter().map(id).collect::<Vec<_>>());
    let mut items = steps(ctx, &ids)?;
    let mut pending=rows(ctx.db,"SELECT id,template_id,requested_by,base_version,proposed_name,proposed_description,proposed_items,requested_at,updated_at
        FROM process_template_change_requests WHERE status='pending' AND requested_by=? AND template_id IN (SELECT value FROM json_each(?))",
        params![ctx.a.uid()?,ids])?;
    decode_fields(&mut pending, &["proposed_items"]);
    let mut changes: HashMap<_, _> = pending
        .into_iter()
        .map(|v| (integer(&v["template_id"]).unwrap_or_default(), v))
        .collect();
    for template in &mut list {
        let key = id(template);
        let org = integer(&template["org_unit_id"]).unwrap_or_default();
        template["items"] = json!(items.remove(&key).unwrap_or_default());
        template["inherited"] = json!(!ctx.org.visible.contains(&org));
        template["can_manage"] = json!(
            org == ctx.org.id
                && (ctx.a.user["role"] == "admin" || template["created_by"] == ctx.a.user["id"])
        );
        template["pending_change"] = changes.remove(&key).unwrap_or_default();
    }
    let mut out = json!({"templates":list});
    if let Some(m) = msg {
        out["message"] = json!(m)
    }
    Ok(out)
}
pub(super) fn approvals(ctx: &Ctx) -> Result<Value> {
    ctx.a.admin()?;
    let status = match ctx.call.q("status") {
        s @ ("approved" | "rejected" | "all") => s,
        _ => "pending",
    };
    let mut changes=rows(ctx.db,"SELECT r.*,t.name AS current_name,t.description AS current_description,t.version AS current_version,
        t.active AS template_active,u.display_name AS requested_by_name,v.display_name AS reviewer_name
        FROM process_template_change_requests r JOIN process_templates t ON t.id=r.template_id AND t.org_unit_id=r.org_unit_id
        JOIN users u ON u.id=r.requested_by LEFT JOIN users v ON v.id=r.reviewer_id WHERE r.org_unit_id=?1 AND (?2='all' OR r.status=?2)
        ORDER BY r.status='pending' DESC,r.updated_at DESC,r.id DESC LIMIT 200",params![ctx.org.id,status])?;
    decode_fields(&mut changes, &["proposed_items"]);
    let items = steps(
        ctx,
        &json!(changes
            .iter()
            .map(|v| &v["template_id"])
            .collect::<Vec<_>>()),
    )?;
    for change in &mut changes {
        change["stale"] = json!(change["base_version"] != change["current_version"]);
        let key = integer(&change["template_id"]).unwrap_or_default();
        change["current_items"] = json!(payload(items.get(&key).map_or(&[], Vec::as_slice)));
    }
    Ok(json!({"approvals":changes}))
}
fn owned(ctx: &Ctx, key: i64) -> Result<Value> {
    let row = one(
        ctx.db,
        "SELECT * FROM process_templates WHERE id=? AND active=1 AND org_unit_id=?",
        [key, ctx.org.id],
    )?
    .ok_or_else(|| Error(404, "当前团队下未找到该流程模板".into()))?;
    if ctx.a.user["role"] != "admin" && row["created_by"] != ctx.a.user["id"] {
        return err(403, "只能管理自己创建的流程模板");
    }
    Ok(row)
}
fn unique(ctx: &Ctx, key: i64, name: &str, code: u16) -> Result<()> {
    if count(ctx.db,"SELECT count(*) FROM process_templates WHERE org_unit_id=? AND active=1 AND lower(name)=lower(?) AND id<>?",
        params![ctx.org.id,name,key])?>0{return err(code,"当前团队已存在同名流程模板")}
    Ok(())
}

fn propose(
    ctx: &Ctx,
    template: &Value,
    name: &str,
    description: &str,
    items: Option<Vec<Value>>,
) -> Result<Value> {
    let key = id(template);
    let items = if let Some(input) = items {
        input
    } else {
        payload(&rows(
            ctx.db,
            "SELECT * FROM process_template_items WHERE template_id=? ORDER BY sort_order,id",
            [key],
        )?)
    };
    let uid = ctx.a.uid()?;
    let stamp = now();
    let revision = &template["version"];
    let request=if let Some(row)=one(ctx.db,"SELECT id FROM process_template_change_requests WHERE template_id=? AND requested_by=? AND status='pending'",[key,uid])?{
        ctx.db.execute("UPDATE process_template_change_requests SET base_version=?,proposed_name=?,proposed_description=?,proposed_items=?,
            requested_at=?,updated_at=? WHERE id=?", params![revision,name,description,json!(items),stamp,stamp,id(&row)])?;
        id(&row)
    }else{
        ctx.db.execute("INSERT INTO process_template_change_requests(template_id,org_unit_id,requested_by,base_version,
            proposed_name,proposed_description,proposed_items,status,requested_at,updated_at) VALUES(?,?,?,?,?,?,?,'pending',?,?)",
            params![key,ctx.org.id,uid,revision,name,description,json!(items),stamp,stamp])?;
        ctx.db.last_insert_rowid()
    };
    ctx.audit().log(
        ctx.db,
        "process_template.change_requested",
        "process_template_change_request",
        request,
        "流程模板变更已提交审批",
        json!({"template_id":key,"name":name,"checklist_count":items.len()}),
    )?;
    Ok(
        json!({"message":"变更已提交管理员审批，正式模板暂未改变","approval_required":true,"request_id":request}),
    )
}
fn publish(
    ctx: &Ctx,
    key: i64,
    base: &Value,
    name: &str,
    description: &str,
    items: Option<&[Value]>,
) -> Result<()> {
    if ctx.db.execute("UPDATE process_templates SET name=?,description=?,updated_at=?,version=version+1 WHERE id=? AND version=? AND active=1 AND org_unit_id=?",
        params![name,description,now(),key,base,ctx.org.id])?!=1{return err(409,"模板已有新版本，请刷新后重试")}
    if let Some(items) = items {
        replace(ctx, key, items)?
    }
    Ok(())
}

pub(super) fn save(ctx: &Ctx, key: Option<i64>) -> Result<Value> {
    let b = &ctx.body;
    let old = key.map(|k| owned(ctx, k)).transpose()?.unwrap_or_default();
    if key.is_some() {
        version(b, &old)?
    }
    let name = text(b.get("name").unwrap_or(&old["name"]));
    let description = text(b.get("description").unwrap_or(&old["description"]));
    if name.is_empty() || name.chars().count() > 80 || description.chars().count() > 1000 {
        return err(400, "模板名称必填，最多 80 字，说明最多 1000 字");
    }
    unique(ctx, key.unwrap_or_default(), name, 400)?;
    let items = b.get("items").map(normalize).transpose()?;
    let (action, key, msg) = if let Some(key) = key {
        if ctx.a.user["role"] != "admin" {
            return propose(ctx, &old, name, description, items);
        }
        publish(
            ctx,
            key,
            &old["version"],
            name,
            description,
            items.as_deref(),
        )?;
        ("process_template.update", key, "流程模板已更新")
    } else {
        let stamp = now();
        let input = items
            .as_ref()
            .ok_or_else(|| Error::bad("请至少添加一个步骤"))?;
        ctx.db.execute("INSERT INTO process_templates(org_unit_id,name,description,active,version,created_by,created_at,updated_at)
            VALUES(?,?,?,1,1,?,?,?)",params![ctx.org.id,name,description,ctx.a.uid()?,stamp,stamp])?;
        let key = ctx.db.last_insert_rowid();
        replace(ctx, key, input)?;
        ("process_template.create", key, "流程模板已创建")
    };
    ctx.audit().log(
        ctx.db,
        action,
        "process_template",
        key,
        msg,
        json!({"name":name,"checklist_count":items.map(|v|v.len()),"org_unit_id":ctx.org.id}),
    )?;
    list(ctx, Some(msg))
}
pub(super) fn review(ctx: &Ctx, key: i64) -> Result<Value> {
    let admin = ctx.a.admin()?;
    let note = text(&ctx.body["review_note"]);
    if note.chars().count() > 500 {
        return err(400, "审批意见不能超过 500 字");
    }
    let (status, msg) = match text(&ctx.body["action"]).to_lowercase().as_str() {
        "approve" => ("approved", "流程模板变更已通过并生效"),
        "reject" => ("rejected", "流程模板变更已驳回"),
        _ => return err(400, "请选择通过或驳回"),
    };
    let change=one(ctx.db,"SELECT r.* FROM process_template_change_requests r JOIN process_templates t ON t.id=r.template_id AND t.org_unit_id=r.org_unit_id
        WHERE r.id=? AND r.status='pending' AND r.org_unit_id=? AND t.active=1",[key,ctx.org.id])?
        .ok_or_else(||Error(404,"待审批变更不存在或已处理".into()))?;
    let tid = integer(&change["template_id"]).ok_or_else(Error::internal)?;
    if status == "approved" {
        let name = text(&change["proposed_name"]);
        unique(ctx, tid, name, 409)?;
        let items = normalize(&parse(&change["proposed_items"]))?;
        publish(
            ctx,
            tid,
            &change["base_version"],
            name,
            text(&change["proposed_description"]),
            Some(&items),
        )?;
    }
    let stamp = now();
    ctx.db.execute("UPDATE process_template_change_requests SET status=?,reviewer_id=?,review_note=?,reviewed_at=?,updated_at=?
        WHERE id=? AND status='pending'",params![status,admin,note,stamp,stamp,key])?;
    ctx.audit().log(
        ctx.db,
        &format!("process_template.change_{status}"),
        "process_template_change_request",
        key,
        msg,
        json!({"template_id":tid,"requester_id":change["requested_by"],"review_note":note}),
    )?;
    Ok(json!({"message":msg}))
}
pub(super) fn remove(ctx: &Ctx, key: i64) -> Result<Value> {
    let old = owned(ctx, key)?;
    let total = count(
        ctx.db,
        "SELECT count(*) FROM process_instances WHERE template_id=?",
        [key],
    )?;
    ctx.db.execute(
        "UPDATE process_templates SET active=0,updated_at=?,version=version+1 WHERE id=?",
        params![now(), key],
    )?;
    ctx.audit().log(
        ctx.db,
        "process_template.delete",
        "process_template",
        key,
        "流程模板已停用",
        json!({"name":old["name"],"historical_instances":total}),
    )?;
    list(ctx, Some("流程模板已停用，已生成的个人流程不受影响"))
}
