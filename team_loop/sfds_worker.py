"""One opt-in, serial timer per Team Loop service. Network requests run outside SQLite writes."""
import json
from pathlib import Path
import re
import threading
import time

from . import config, release_sfds, star_sfds, star_oauth
from .common import connect, now_iso, parse_cookies
from .database import organization_rows
from .release_schema import ensure_release_schema
from .star_sfds import SyncError


def load_settings(path):
    cfg = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    minutes, teams = cfg.get("intervalMinutes", 30), cfg["teams"]
    if type(minutes) is not int or not 1 <= minutes <= 1440 or not isinstance(teams, dict) or not teams:
        raise ValueError
    credential_files = set()
    for route, team in teams.items():
        if not re.fullmatch(r"[a-z0-9-]+(?:/[a-z0-9-]+)*", route) or not isinstance(team, dict):
            raise ValueError
        names = team.get("cookieNames", [])
        secret = team.get("cookieFile")
        if "oauth" in team:
            star_oauth.validate(team["oauth"])
            path = Path(team["oauth"]["credentialFile"]).resolve()
            if path in credential_files:
                raise ValueError
            credential_files.add(path)
        for name, default, minimum, maximum in (("pageSize", 10, 1, 100), ("timeoutSeconds", 12, 3, 60)):
            value = team.get(name, default)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError
        if (not re.fullmatch(r"[0-9]{1,32}", team["pbiId"])
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", team["subSystem"])
                or team.get("listEndpoint", "auto") not in ("auto", star_sfds.LIST, star_sfds.RELATION)
                or not isinstance(names, list) or sum((bool(names), bool(secret), "oauth" in team)) != 1
                or any(not re.fullmatch(r"[A-Za-z0-9_.-]+", n) or n.lower() == "weekly_session" for n in names)
                or secret and not Path(secret).is_absolute()):
            raise ValueError
    return minutes * 60, teams


def read_secret(path):
    try:
        with open(path, "r", encoding="ascii") as file:
            value = file.read(16385).strip()
    except (OSError, ValueError):
        raise SyncError("无法读取 STAR 的专用 Cookie 文件") from None
    pairs = [part.strip().partition("=") for part in value.split(";") if part.strip()]
    if (not pairs or len(value) > 16384 or re.search(r"[\x00-\x1f\x7f]", value)
            or any(not sep or not v or not re.fullmatch(r"[A-Za-z0-9_.-]+", k) or k.lower() == "weekly_session"
                   for k, sep, v in pairs)):
        raise SyncError("STAR Cookie 文件内容不正确")
    return value


def org_id(db, route):
    return next((u["id"] for u in organization_rows(db) if u["path"].lower() == route), None)


def valid_session(db, session, org):
    return db.execute("""SELECT 1 FROM auth_sessions s JOIN users u ON u.id=s.user_id
        LEFT JOIN module_permissions p ON p.user_type_key=u.user_type AND p.module_key='releases'
        WHERE s.id=? AND u.id=? AND s.revoked_at IS NULL AND s.expires_at>? AND u.active=1
        AND u.auth_source IN ('oauth2','oidc') AND (u.role='admin' OR
        (u.org_unit_id=? AND p.can_view=1 AND p.can_create=1 AND p.can_edit=1))""",
        (session[0], session[1], now_iso(), org)).fetchone() is not None


class Worker:
    def __init__(self, interval, teams):
        self.teams = teams
        self.interval = interval
        self.sessions = {}
        self.next_run = {}
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="sfds-sync", daemon=True)

    def offer(self, db, unit, user, session_id, header):
        # Only SSO cookies explicitly shared with this site and allowlisted for this team.
        route = unit["path"].lower()
        team = self.teams.get(route)
        if not team or not user or not team.get("cookieNames") or user.get("auth_source") not in ("oauth2", "oidc"):
            return
        available = parse_cookies(header)
        if not all(available.get(n) for n in team["cookieNames"]):
            return
        cookie = "; ".join(n+"="+available[n] for n in team["cookieNames"])
        session = (session_id, user["id"], cookie, unit["id"])
        if len(cookie) > 16384 or re.search(r"[^ -~]", cookie) or not valid_session(db, session, unit["id"]):
            return
        with self.lock:
            if route not in self.sessions:
                self.next_run[route] = 0
                self.wake.set()
            self.sessions[route] = session

    def schedule_now(self, route):
        with self.lock:
            self.next_run[route] = 0
            self.wake.set()

    def refresh(self, db, unit, *, enqueue=False):
        """Share one queue with the timer. A second click joins a pending or running sync."""
        route, org = unit["path"].lower(), unit["id"]
        team = self.teams[route]
        if team.get("oauth"):
            revision = star_oauth.fingerprint(route, team, self.interval)
            if not star_oauth.approval(db, org, revision):
                return {"busy": False, "reason": "本团队的 STAR 同步尚未授权，请联系根管理员"}
        with self.lock:
            if team.get("cookieNames"):
                session = self.sessions.get(route)
                if not session or session[3] != org or not valid_session(db, session, org):
                    return {"busy": False, "reason": "请用有版本维护权限的账号通过 SSO 登录，并检查共享 Cookie 配置"}
            # run() claims the route with +inf before releasing the lock for network I/O.
            busy = self.next_run.get(route) in (0, float("inf"))
            if enqueue and not busy:
                self.next_run[route] = 0
                self.wake.set()
            return {"busy": busy or enqueue}

    def sync(self, route):
        team = self.teams[route]
        with self.lock:
            session = self.sessions.get(route)
        with connect() as db:
            ensure_release_schema(db)
            org = org_id(db, route)
            if org is None:
                raise SyncError("找不到配置的团队路径")
            oauth = team.get("oauth")
            if oauth:
                revision = star_oauth.fingerprint(route, team, self.interval)
                grant = star_oauth.approval(db, org, revision)
                if not grant:
                    return
            old = release_sfds.documents(db, org)
            state = release_sfds.summary(db, org)

        def check(db):
            if org_id(db, route) != org:
                raise SyncError("团队路径发生变更，已取消本轮同步")
            if oauth and grant != star_oauth.approval(db, org, revision):
                raise SyncError("STAR 同步授权已变更，本轮已取消")
            if session and (session[3] != org or not valid_session(db, session, org)):
                raise SyncError(star_sfds.LOGIN_ERROR)

        try:
            timeout = team.get("timeoutSeconds", 12)
            if oauth:
                token = star_oauth.Token(route, oauth, timeout)
            elif team.get("cookieFile"):
                cookie = read_secret(team["cookieFile"])
            elif session:
                cookie = session[2]
            else:
                raise SyncError("等待本团队有版本维护权限的 SSO 会话，请检查共享 Cookie 配置")

            def request(path, body):
                if self.stop.is_set():
                    raise SyncError("服务停止，本轮同步已取消")
                if session or oauth:
                    with connect() as db:
                        check(db)
                if oauth:
                    access = token.get()
                    with connect() as db:
                        check(db)
                    try:
                        return star_sfds.post(path, body, bearer=access, timeout=timeout)
                    except SyncError as exc:
                        if str(exc) == star_sfds.LOGIN_ERROR:
                            raise star_oauth.Reauthorize("STAR 拒绝 Bearer 令牌，任务已停用，请核对接口与读取范围") from None
                        raise
                options = {"timeout": timeout} if "timeoutSeconds" in team else {}
                return star_sfds.post(path, body, cookie, **options)

            previous = state and state["stats"].get("endpoint")
            docs, stats = star_sfds.collect(team, old, request, previous)
            # Avoid rewriting completed history or taking the write lock for comparisons.
            changes = {no: doc for no, doc in docs.items() if doc != old.get(no)}
            with connect() as db:
                db.execute("BEGIN IMMEDIATE")
                check(db)
                release_sfds.save_snapshot(db, org, changes, stats, session[1] if session else None)
            print(f"SFDS 同步成功 org={org} 特性={len(docs)} 查询={stats['fetched']} 跳过={stats['skipped']}", flush=True)
        except Exception as exc:
            message = str(exc) if isinstance(exc, SyncError) else "SFDS 同步异常，已保留上次成功的数据"
            if session and message == star_sfds.LOGIN_ERROR:
                with self.lock:
                    if self.sessions.get(route) == session:
                        self.sessions.pop(route)
            with connect() as db:
                if oauth and isinstance(exc, star_oauth.Reauthorize):
                    db.execute("DELETE FROM sfds_approvals WHERE id=? AND org_id=?", (grant, org))
                db.execute("""INSERT INTO rel_sfds_sync(org,last_attempt,error) VALUES(?,?,?)
                    ON CONFLICT(org) DO UPDATE SET last_attempt=excluded.last_attempt, error=excluded.error""",
                    (org, now_iso(), message))
            raise SyncError(message) from None

    def run(self):
        while not self.stop.is_set():
            self.wake.clear()
            for route in self.teams:
                if self.stop.is_set():
                    return
                with self.lock:
                    if time.monotonic() < self.next_run.get(route, 0):
                        continue
                    self.next_run[route] = float("inf")
                try:
                    self.sync(route)
                except Exception as exc:
                    print("SFDS 同步失败", str(exc) if isinstance(exc, SyncError) else type(exc).__name__, flush=True)
                finally:
                    with self.lock:
                        if self.next_run[route] != 0:
                            self.next_run[route] = time.monotonic() + self.interval
            with self.lock:
                delay = min(self.next_run.values()) - time.monotonic()
            self.wake.wait(max(0, delay))

    def close(self):
        self.stop.set()
        self.wake.set()
        self.thread.join(timeout=2)
        with self.lock:
            self.sessions.clear()


def start():
    if not config.SFDS_CONFIG:
        return None
    try:
        worker = Worker(*load_settings(config.SFDS_CONFIG))
    except (OSError, TypeError, ValueError, AttributeError, KeyError):
        print("SFDS 配置无效，未启动定时任务，请检查 TEAM_LOOP_SFDS_CONFIG", flush=True)
        return None
    worker.thread.start()
    return worker
