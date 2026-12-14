"""CPD snapshots: machine-only ingestion; read access follows Team Loop modules."""
import datetime as dt
import json
import re
import secrets
import time

from ..common import AppError, connect, read_json, token_digest
from ..database import write_audit
from ..config import DEPLOY_ENV
from ..cpd import STAGES, summarize

STATES = {"running", "question", "pending_images", "review", "ready", "failed", "done", "archived", "unverified"}
FIELDS = {"attempts", "done", "failed", "samples", "ms", "tokens", "known"}


def require(condition):
    if not condition:
        raise AppError(400, "CPD 数据格式或取值无效")


def number(value, limit=10**9):
    return type(value) is int and 0 <= value <= limit


def body(handler):
    size = handler.headers.get("Content-Length", "")
    if not re.fullmatch(r"[0-9]{1,5}", size) or not 0 < int(size) <= 16384:
        raise AppError(413, "CPD 请求须在 16 KiB 以内")
    if handler.headers.get_content_type() != "application/json":
        raise AppError(415, "请发送 JSON")
    try:
        data = read_json(handler)
    except (ValueError, RecursionError) as error:
        raise AppError(400, "无效 JSON") from error
    require(isinstance(data, dict))
    return data


def validate(data, now):
    require(set(data) == {"version", "source", "profile", "run", "directory", "revision", "started",
                          "updated", "stage", "status", "stages"})
    require(number(data["version"]) and data["version"] == 1)
    require(number(data["profile"], 2**63 - 1) and data["profile"] > 0)
    for field in ("run", "directory"):
        require(isinstance(data[field], str) and re.fullmatch("[0-9a-f]{16}", data[field]))
    require(number(data["revision"], 2**63 - 1) and data["revision"] > 0)
    require(all(number(data[key], now + 300) for key in ("started", "updated")))
    require(0 < data["started"] <= data["updated"])
    require(isinstance(data["status"], str) and data["status"] in STATES and data["stage"] in STAGES)
    if data["status"] == "done":
        require(data["stage"] == "release")
    if data["status"] in ("review", "pending_images"):
        require(data["stage"] == "word")
    stages = data["stages"]
    require(isinstance(stages, dict) and set(stages) == set(STAGES))
    for counts in stages.values():
        require(isinstance(counts, dict) and set(counts) == FIELDS)
        require(all(number(v, 10**13 if k in ("ms", "tokens") else 10**6) for k, v in counts.items()))
        require(counts["done"] + counts["failed"] <= counts["attempts"])
        require(max(counts["samples"], counts["known"]) <= counts["attempts"])
        require((counts["samples"] or not counts["ms"]) and (counts["known"] or not counts["tokens"]))
    require(any(stages[key]["attempts"] for key in STAGES[:3]))
    if data["status"] == "done":
        # A Word attempt can end in pending_images and be completed by manual review.
        require(stages["release"]["done"] and all(stages[key]["attempts"] for key in STAGES[:3]))


class CpdHandlerMixin:
    def cpd_transport(self):
        local_test = (DEPLOY_ENV in {"development", "gray"} and self.client_address[0] in {"127.0.0.1", "::1"}
                      and not self.headers.get("X-Forwarded-For") and not self.headers.get("X-Forwarded-Proto"))
        if not self.request_is_https() and not local_test:
            raise AppError(426, "CPD 凭据传输需要 HTTPS")

    def manage_cpd_source(self, user):
        self.cpd_transport()
        data = body(self)
        action = data.get("action")
        require(action in ("create", "rotate", "disable"))
        token = None if action == "disable" else secrets.token_urlsafe(32)
        digest = token_digest(token) if token else None
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            org = self.organization_context(conn, user)["selected"]
            require(org and type(data.get("org")) is int and data["org"] == org["id"])
            if action == "create":
                name = data.get("name")
                require(isinstance(name, str) and re.fullmatch(r"[\w .-]{1,48}", name) and name.strip())
                source = secrets.token_hex(8)
                cursor = conn.execute("INSERT OR IGNORE INTO cpd_sources(id,org_unit_id,name,token_hash) VALUES(?,?,?,?)",
                                      (source, org["id"], name.strip(), digest))
                if not cursor.rowcount:
                    raise AppError(409, "该团队已有同名上报源，请使用其他名称")
            else:
                source = data.get("source")
                require(isinstance(source, str))
                if not conn.execute("UPDATE cpd_sources SET token_hash=? WHERE id=? AND org_unit_id=?",
                                    (digest, source, org["id"])).rowcount:
                    raise AppError(404, "当前团队未找到上报源")
            write_audit(conn, user, "cpd." + action, "cpd_source", org["id"],
                        "管理 CPD 上报源", {"source": source}, self.client_address[0])
        return {"source": source, "token": token}

    def receive_cpd(self):
        self.cpd_transport()
        match = re.fullmatch("Bearer ([A-Za-z0-9_-]{43})", self.headers.get("Authorization", ""))
        if not match:
            raise AppError(401, "需要 CPD 上报凭据")
        digest = token_digest(match[1])
        data = body(self)
        now = int(time.time())
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            source = conn.execute("""SELECT s.id, s.org_unit_id FROM cpd_sources s
                JOIN org_units o ON s.org_unit_id=o.id AND o.active=1 WHERE s.token_hash=?""",
                                  (digest,)).fetchone()
            if not source or source["id"] != data.get("source"):
                raise AppError(403, "上报源或凭据无效")
            validate(data, now)
            args = {**data, "stages": json.dumps(data["stages"], sort_keys=True)}
            changed = conn.execute("""INSERT INTO cpd_runs
                (source_id,profile,run,directory,revision,started,updated,status,stage,stages)
                VALUES(:source,:profile,:run,:directory,:revision,:started,:updated,:status,:stage,:stages)
                ON CONFLICT(source_id,profile,run) DO UPDATE SET
                  revision=excluded.revision,started=excluded.started,updated=excluded.updated,
                  directory=excluded.directory,status=excluded.status,stage=excluded.stage,stages=excluded.stages
                WHERE excluded.revision > cpd_runs.revision""", args).rowcount
            if changed:
                conn.execute("UPDATE cpd_sources SET last_seen=? WHERE id=?", (now, source["id"]))
                write_audit(conn, None, "cpd.snapshot", "cpd_source", source["org_unit_id"],
                            "更新 CPD 工作流", {"source": source["id"], "run": data["run"]}, self.client_address[0])
        return {"ack": [data[k] for k in ("source", "profile", "run", "revision")], "changed": bool(changed)}

    def cpd_summary(self, user, query):
        tz = dt.timezone(dt.timedelta(hours=8))
        today = dt.datetime.now(tz).date()
        try:
            start = dt.date.fromisoformat(query.get("from", [today.replace(day=1).isoformat()])[0])
            end = dt.date.fromisoformat(query.get("to", [today.isoformat()])[0])
            require(0 <= (end - start).days < 366)
            lower = int(dt.datetime.combine(start, dt.time.min, tz).timestamp())
            upper = int(dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min, tz).timestamp())
        except (ValueError, OverflowError) as error:
            raise AppError(400, "请选择有效日期") from error
        scope = query.get("scope", ["unit"])[0]
        require(scope in ("unit", "tree"))
        with connect() as conn:
            context = self.organization_context(conn, user)
            org = context["selected"]
            if not org:
                raise AppError(403, "请选择可访问的团队")
            teams = {org["id"]: org["name"]}
            if scope == "tree":
                teams.update({unit["id"]: unit["name"] for unit in context["accessible"]
                              if unit["id"] in context["visible_ids"] and unit["path"].startswith(org["path"] + "/")})
            ids = ",".join("?" for _ in teams)
            rows = conn.execute(f"""SELECT r.*,s.org_unit_id,s.name AS source_name,s.last_seen
                    FROM cpd_sources s JOIN cpd_runs r ON r.source_id=s.id
                    WHERE s.org_unit_id IN ({ids}) AND r.started>=? AND r.started<?
                    ORDER BY r.updated DESC""", [*teams, lower, upper])
            result = summarize(rows, teams, int(time.time()))
            if user and user["role"] == "admin":
                result["sources"] = [dict(row) for row in conn.execute(
                    """SELECT id,name,last_seen,token_hash IS NOT NULL AS enabled FROM cpd_sources
                       WHERE org_unit_id=? ORDER BY name""", (org["id"],))]
        return {**result, "org": org["id"], "team": org["name"], "scope": scope}
