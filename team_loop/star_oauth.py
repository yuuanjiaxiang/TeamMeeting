"""Noninteractive STAR authorization. The provider and client are fixed by server config.
Only a provisioned task credential is read here. Login sessions are never serialized.
"""
import base64
import hashlib
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from urllib.parse import quote_plus, urlencode, urlsplit

from . import config
from .star_sfds import SyncError

LIMIT = 65536


class Reauthorize(SyncError):
    """Non-retryable refresh failure. Disable the corresponding approval."""


def validate(spec):
    if not isinstance(spec, dict) or set(spec) - {"tokenEndpoint", "credentialFile", "clientId", "clientAuth"}:
        raise ValueError
    url = urlsplit(spec["tokenEndpoint"])
    file = Path(spec["credentialFile"])
    if (url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None
            or url.query or url.fragment or not url.path.startswith("/") or url.path.startswith("//")
            or not re.fullmatch(r"[a-zA-Z0-9.-]+", url.hostname) or url.port == 0
            or not re.fullmatch(r"[!-~]+", spec["tokenEndpoint"])
            or not re.fullmatch(r"[ -~]{1,256}", spec["clientId"]) or not spec["clientId"].strip()
            or spec.get("clientAuth", "basic") not in ("basic", "post", "none")
            or not file.is_absolute() or any(directory in file.resolve().parents
                for directory in (config.STATIC_DIR.resolve(), config.BACKUP_DIR.resolve(), config.DATA_DIR.resolve()))):
        raise ValueError


def fingerprint(route, team, interval):
    # Changing a task's scope, OAuth client or token endpoint requires new consent.
    config_bytes = json.dumps([route, team, interval], sort_keys=True).encode()
    return hashlib.sha256(config_bytes).hexdigest()


def approval(db, org, revision):
    grant = db.execute("""SELECT g.id FROM sfds_approvals g JOIN atlas_authority a ON a.user_id=g.granted_by
        JOIN users u ON u.id=g.granted_by WHERE g.org_id=? AND g.revision=?
        AND u.role='admin' AND u.active=1 AND u.classification_pending=0 AND u.user_type!='guest'""",
        (org, revision)).fetchone()
    return grant[0] if grant else None


def _read(path, spec, route):
    meta = path.lstat()
    if (not stat.S_ISREG(meta.st_mode) or meta.st_size > LIMIT or meta.st_nlink != 1 or
            os.name == "posix" and (meta.st_mode & 0o077 or path.parent.stat().st_mode & 0o022)):
        raise SyncError("STAR 凭据必须是专用文件，请检查目录和文件权限")
    value = json.loads(path.read_bytes())
    if (not isinstance(value, dict) or value.get("team") != route
            or value.get("token_endpoint") != spec["tokenEndpoint"] or value.get("client_id") != spec["clientId"]
            or not isinstance(value.get("refresh_token"), str) or not value["refresh_token"]
            or spec.get("clientAuth", "basic") != "none" and
            (not isinstance(value.get("client_secret"), str) or not value["client_secret"])):
        raise SyncError("STAR 凭据与团队或 OAuth 客户端不匹配")
    return value


def _rotate(path, old, token):
    if not isinstance(token, str) or not token:
        raise ValueError
    raw = json.dumps(dict(old, refresh_token=token), ensure_ascii=False).encode()
    if len(raw) > LIMIT or json.loads(path.read_bytes()) != old:
        raise ValueError
    temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".star-", delete=False)
    try:
        with temp:
            temp.write(raw)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def _exchange(spec, secret, timeout):
    url = urlsplit(spec["tokenEndpoint"])
    form = {"grant_type": "refresh_token", "refresh_token": secret["refresh_token"]}
    headers = {"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"}
    auth = spec.get("clientAuth", "basic")
    if auth == "basic":
        credentials = quote_plus(spec["clientId"]) + ":" + quote_plus(secret["client_secret"])
        headers["Authorization"] = "Basic " + base64.b64encode(credentials.encode()).decode()
    else:
        form["client_id"] = spec["clientId"]
        if auth == "post":
            form["client_secret"] = secret["client_secret"]
    conn = HTTPSConnection(url.hostname, url.port, timeout=timeout)
    try:
        conn.request("POST", url.path, body=urlencode(form), headers=headers)
        response = conn.getresponse()
        if response.status not in (200, 400, 401):
            raise SyncError("STAR OAuth 令牌服务请求失败，请检查地址和网络")
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError
        if result.get("error") in ("invalid_grant", "invalid_client", "unauthorized_client"):
            raise Reauthorize("STAR OAuth 授权已失效，任务已停用。请更新专用凭据并重新授权")
        if response.status != 200 or "error" in result:
            raise SyncError("STAR OAuth 刷新失败，请检查客户端和授权范围")
        return result
    finally:
        conn.close()


class Token:
    """Access token is kept in memory for one scan only, including pagination."""
    def __init__(self, route, spec, timeout):
        self.route, self.spec, self.timeout = route, spec, timeout
        self.until, self.access = 0, None

    def get(self):
        if time.monotonic() < self.until:
            return self.access
        path = Path(self.spec["credentialFile"])
        try:
            secret = _read(path, self.spec, self.route)
            result = _exchange(self.spec, secret, self.timeout)
            if "refresh_token" in result and result["refresh_token"] != secret["refresh_token"]:
                try:
                    _rotate(path, secret, result["refresh_token"])
                except (OSError, ValueError, TypeError):
                    raise Reauthorize("无法安全保存轮换的刷新令牌，任务已停用，请重新授权") from None
            access = result.get("access_token")
            if (str(result.get("token_type")).lower() != "bearer" or not isinstance(access, str)
                    or not re.fullmatch(r"[A-Za-z0-9._~+/\-]{1,16384}=*", access)):
                raise SyncError("STAR OAuth 未返回有效的 Bearer 访问令牌")
            ttl = int(result.get("expires_in", 300))
            if ttl <= 0:
                raise ValueError
        except (HTTPException, OSError, ValueError, TypeError, OverflowError, RecursionError):
            raise SyncError("STAR OAuth 凭据读取、网络连接或响应异常") from None
        self.access = access
        self.until = time.monotonic() + ttl - min(30, ttl / 5)
        return self.access
