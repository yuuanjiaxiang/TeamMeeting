"""Version management: per-team reads, two-phase import and targeted updates."""
import base64
import hashlib
import json
import re

from .. import release_queries as queries, release_sfds
from ..common import AppError, connect, read_json
from ..database import write_audit
from ..release_calendar import milestone, year
from ..release_excel import read_workbook, workbook, ROUTES, TICKETS
from ..release_example import plan_example, ticket_example
from ..release_import import Importer, InvalidRow, check_link, feed_rows, methods, preset_rows
from ..release_flow import add_target, date_value, fork_feature, update_intent, update_node, update_origin, update_ticket
from ..release_schema import ensure_release_schema
from ..release_trunks import advance, catalog, create_trunk, inherit, propagate

READS = {"sfds": release_sfds.catalog, "calendar": queries.calendar, "year": year, "trunks": catalog, "package": queries.package, "trace": queries.trace,
         "search": queries.search, "branches": queries.branches, "versions": queries.versions}
CORRECTIONS = {"intent": update_intent, "node": update_node, "ticket": update_ticket, "origin": update_origin}


def parse_import(body):
    if ("feed" in body) == ("file" in body):
        raise AppError(400, "请选择工作簿或提供工单数组")
    if "feed" in body:
        return feed_rows(body["feed"])
    try:
        raw = base64.b64decode(body["file"], validate=True)
    except (ValueError, TypeError) as exc:
        raise AppError(400, "文件编码不正确") from exc
    if len(raw) > 8 * 1024**2:
        raise AppError(413, "文件超过 8 MB，请分批导入")
    sheets = read_workbook(raw)
    expected = "tickets" if TICKETS in sheets else "plan"
    if body.get("kind", expected) != expected:
        raise AppError(400, "请从「导入工单关联」选择此文件" if TICKETS in sheets else "请从「导入排期」选择此文件")
    return sheets


def edit(db, org, op, body):
    if op == "strategy":
        name = body.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[^+,，、\x00-\x1f]{1,32}", name.strip()):
            raise AppError(400, "验证策略应为 1 至 32 字且不含分隔符")
        if name.strip() in methods(db, org):
            raise AppError(400, "验证策略已存在")
        db.execute("INSERT INTO rel_strategy(org,name) VALUES(?,?)", (org, name.strip()))
        return
    if type(body.get("id")) is not int:
        raise AppError(400, "请选择交付记录")
    if op == "route":
        row = db.execute("""SELECT f.code AS 特性编号,v.code AS 子系统节点,n.trunk AS 目标主干,n.code AS 目标节点"""
                         + queries.JOIN + " WHERE r.org=? AND r.id=?", (org, body["id"])).fetchone()
        if not row:
            raise AppError(404, "找不到目标包")
        if type(body.get("confirmed")) is not bool:
            raise AppError(400, "请确认随包状态")
        update = {**row, "确认随包": "是" if body["confirmed"] else "否"}
        if "planned" in body:
            if type(body["planned"]) is not bool:
                raise AppError(400, "请确认计划带入状态")
            update["计划带入"] = "是" if body["planned"] else "否"
        if body["confirmed"] and body.get("merged") == "":
            raise AppError(400, "确认随包时不能清空实际合入时间")
        for key, field in (("plan", "计划合入"), ("merged", "实际合入")):
            if key in body:
                if not isinstance(body[key], str):
                    raise AppError(400, "日期格式不正确")
                update[field] = body[key]
        result = Importer(db, org, True).run({ROUTES: [(1, update)]})
        if result["errors"]:
            raise AppError(400, result["errors"][0][-1])
        # Spreadsheet blanks are ignored. Only explicitly cleared form fields reset dates.
        for key, label in (("plan", "计划合入"), ("merged", "实际合入"), ("feature_test_plan", "特性转测")):
            if key in body and (key == "feature_test_plan" or body[key] == ""):
                db.execute(f"UPDATE rel_route SET {key}=? WHERE org=? AND id=?",
                           (date_value(body[key], label), org, body["id"]))
        return
    row = db.execute("""SELECT r.*, n.trunk FROM rel_link l JOIN rel_ticket t ON t.id=l.ticket
        JOIN rel_route r ON r.id=l.route JOIN rel_node n ON n.id=r.target
        WHERE l.org=? AND l.id=? AND t.kind='sr'""", (org, body["id"])).fetchone()
    if not row:
        raise AppError(404, "找不到该 SR 关联")
    keys = ("strategy", "verification", "delivery", "evidence", "verified_node")
    if any(not isinstance(body.get(k), str) for k in keys):
        raise AppError(400, "请提交完整的 SR 状态")
    record = {k: body[k].strip() for k in keys}
    if not record["strategy"] or len(record["strategy"]) > 160:
        raise AppError(400, "请勾选验证策略，组合长度不能超过 160 字")
    node = db.execute("SELECT id FROM rel_node WHERE org=? AND trunk=? AND code=?",
                      (org, row["trunk"], record.pop("verified_node"))).fetchone()
    record["verified_at"] = node["id"] if node and record["verification"] != "未验证" else None
    record["delivered_at"] = row["target"] if record["delivery"] == "已交付" else None
    try:
        check_link(record, methods(db, org), row)
    except InvalidRow as exc:
        raise AppError(400, "：".join(exc.args)) from exc
    db.execute("""UPDATE rel_link SET sfds_auto=0, strategy=:strategy, verification=:verification, delivery=:delivery,
        verified_at=:verified_at, delivered_at=:delivered_at, evidence=:evidence WHERE org=:org AND id=:id""",
        dict(record, org=org, id=body["id"]))


class ReleaseHandlerMixin:
    def route_releases(self, user, method, parts, query):
        op = parts[0] if len(parts) == 1 else ""
        options = {k: v[0] for k, v in query.items()}
        if method == "GET" and op in {"template", "trunks"}:
            self.require_module(user, "releases", "create")
            self.require_module(user, "releases", "edit")
        if method == "GET" and op == "template":
            sample = options.get("sample") == "1"
            kind = options.get("kind", "plan")
            if kind == "tickets":
                raw = workbook(ticket_example() if sample else {TICKETS: []})
            elif kind == "details":
                from ..release_example import example
                raw = workbook(example() if sample else {ROUTES: []})
            elif kind == "plan":
                raw = workbook(plan_example() if sample else None)
            else:
                raise AppError(400, "未知模板")
            return {"file": base64.b64encode(raw).decode("ascii")}
        refreshing = method == "POST" and op == "sfds"
        importing = method == "POST" and op in {"preview", "apply", "preset"}
        editing = method == "PATCH" and (op in {"sr", "route", "strategy"} or op in CORRECTIONS)
        forking = method == "POST" and op in {"fork", "target"}
        marking = op == "milestone" and method in {"POST", "PATCH", "DELETE"}
        configuring = method == "POST" and op in {"trunk", "inherit"}
        changing = editing or forking or marking or configuring or (importing and op == "preset")
        if not (method == "GET" and op in READS or importing or changing or refreshing):
            raise AppError(404, "没有该版本管理接口")
        if importing or changing or refreshing:
            self.require_module(user, "releases", "view")
            if importing or forking or configuring or refreshing:
                self.require_module(user, "releases", "edit")
            length = int(self.headers.get("Content-Length") or 0)
            if refreshing and not 0 <= length <= 1024:
                raise AppError(413, "刷新仅需提交空对象")
            if not refreshing and not 0 < length <= 12 * 1024**2:
                raise AppError(413, "请选择非空文件，超过 8 MB 请分批导入")
            body = read_json(self)
            if not isinstance(body, dict):
                raise AppError(400, "请提交 JSON 对象")
            if refreshing and body:
                raise AppError(400, "刷新仅使用当前团队已有的 STAR 配置，请提交空对象")
            if op == "intent" and body.get("target") is not None:
                self.require_module(user, "releases", "create")
            if forking and "convert" in body:
                self.require_module(user, "releases", "delete")
            if op == "preset":
                sheets = preset_rows(body.get("rows"))
            elif importing:
                sheets = parse_import(body)
                digest = hashlib.sha256(json.dumps(sheets, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

        with connect() as db:
            ensure_release_schema(db)
            db.execute("BEGIN IMMEDIATE" if changing or refreshing or op == "apply" else "BEGIN")
            unit = self.organization_context(db, user)["selected"]
            path = (self.headers.get("X-Team-Org-Path") or "").strip().strip("/").lower().removeprefix("org/")
            if not unit or path and path != unit["path"].lower():
                raise AppError(403, "无权访问该团队")
            org = unit["id"]
            version = db.execute("SELECT revision FROM rel_version WHERE org=?", (org,)).fetchone()
            serial = version[0] if version else 0
            worker = getattr(self.server, "sfds_worker", None)
            if op == "sfds":
                if worker and unit["path"].lower() in worker.teams:
                    if refreshing:
                        worker.offer(db, unit, user, getattr(self, "current_session_id", None), self.headers.get("Cookie"))
                    refresh = worker.refresh(db, unit, enqueue=refreshing)
                else:
                    refresh = {"busy": False, "reason": "当前团队未配置 STAR 同步，请联系管理员"}
                if refreshing:
                    if refresh.get("reason"):
                        raise AppError(409, refresh["reason"])
                    write_audit(db, user, "releases.sfds.refresh", "release", org, "手动刷新特性与需求", {})
                    return {"refresh": refresh}
                result = ({"sync": release_sfds.summary(db, org)} if options.get("status") == "1"
                          else release_sfds.catalog(db, org, options))
                return dict(result, refresh=refresh, serial=serial)
            if method == "GET":
                result = READS[op](db, org, options)
                if op in {"calendar", "year"}:
                    result["team"] = unit["name"]
                    if worker:
                        worker.offer(db, unit, user, getattr(self, "current_session_id", None), self.headers.get("Cookie"))
                    result["sfds"] = release_sfds.summary(db, org)
                    if not result["sfds"] and worker and unit["path"].lower() in worker.teams:
                        result["sfds"] = {"pending": True}
                if op == "trace":
                    result["sfds"] = release_sfds.for_feature(db, org, result["feature"]["id"], options)
                return dict(result, serial=serial)
            if changing and (type(body.get("serial")) is not int or body["serial"] != serial):
                raise AppError(409, "版本数据已更新，请刷新后重试")
            if configuring:
                report = (create_trunk if op == "trunk" else inherit)(db, org, body)
                metadata = report
            elif marking:
                report = milestone(db, org, method, body)
                metadata = {**report, "method": method}
            elif op in CORRECTIONS:
                report = CORRECTIONS[op](db, org, body)
                metadata = {"id": body.get("id")}
            elif forking:
                report = {"fork": fork_feature, "target": add_target}[op](db, org, body)
                metadata = {**report, "converted_from": body.get("convert")}
            elif importing:
                if op != "preset":
                    token = hashlib.sha256(f"{org}:{user['id']}:{serial}:{digest}".encode()).hexdigest()
                    if op == "apply" and body.get("token") != token:
                        raise AppError(409, "数据或文件已变化，请重新预览")
                importer = Importer(db, org, op != "preview")
                report = importer.run(sheets)
                if op == "preview":
                    return dict(report, token=None if report["invalid"] else token)
                if report["invalid"]:
                    if op == "preset":
                        _, line, field, reason = report["errors"][0]
                        raise AppError(400, f"第 {line} 行 · {field} · {reason}")
                    raise AppError(400, "存在错误行，未写入任何数据")
                if op == "preset":
                    report["target"] = importer.first_target
                if not (report["created"] or report["updated"]):
                    return dict(report, serial=serial)
                metadata = {k: report[k] for k in ("created", "updated", "unchanged")}
            else:
                edit(db, org, op, body)
                report, metadata = {}, {"id": body.get("id")}
            if op in {"apply", "preset", "fork", "target", "origin", "intent"}:
                release_sfds.reconcile(db, org)
            advance(db, org)
            if op in {"inherit", "preset", "apply", "node", "fork"}:
                propagate(db, org, user)
            write_audit(db, user, "releases."+op, "release", org, "更新版本管理", metadata)
            return dict(report, serial=serial+1)
