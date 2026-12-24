from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen
import argparse
import base64
from contextlib import contextmanager
import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import traceback
import uuid


def _env_int(name, default, minimum, maximum):
    try:
        value = int(os.environ.get(name) or default)
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"
DATA_DIR = Path(os.environ.get("TEAM_LOOP_DATA_DIR") or (ROOT / "data")).resolve()
DB_PATH = Path(os.environ.get("TEAM_LOOP_DB_PATH") or (DATA_DIR / "weekly_team.db")).resolve()
BACKUP_DIR = Path(os.environ.get("TEAM_LOOP_BACKUP_DIR") or (DATA_DIR / "backups")).resolve()
DEPLOY_ENV = (os.environ.get("TEAM_LOOP_ENV") or "development").strip().lower()
SFDS_CONFIG = (os.environ.get("TEAM_LOOP_SFDS_CONFIG") or "").strip()
RELEASE_ID = (os.environ.get("TEAM_LOOP_RELEASE") or "local").strip()
TRUST_PROXY = (os.environ.get("TEAM_LOOP_TRUST_PROXY") or "").strip().lower() in {"1", "true", "yes", "on"}
REQUIRE_HTTPS = (os.environ.get("TEAM_LOOP_REQUIRE_HTTPS") or "0").strip().lower() in {"1", "true", "yes", "on"}
SQLITE_BUSY_TIMEOUT_MS = _env_int("TEAM_LOOP_SQLITE_BUSY_TIMEOUT_MS", 15000, 1000, 120000)
HTTP_MAX_WORKERS = _env_int("TEAM_LOOP_HTTP_MAX_WORKERS", 64, 8, 256)
HTTP_REQUEST_QUEUE_SIZE = _env_int("TEAM_LOOP_HTTP_REQUEST_QUEUE_SIZE", 256, 32, 1024)
SSO_HTTP_POOL_SIZE = _env_int("TEAM_LOOP_SSO_HTTP_POOL_SIZE", 32, 2, 128)
SSO_HTTP_TIMEOUT_SECONDS = _env_int("TEAM_LOOP_SSO_HTTP_TIMEOUT_SECONDS", 12, 3, 60)
SSO_HTTP_IDLE_SECONDS = _env_int("TEAM_LOOP_SSO_HTTP_IDLE_SECONDS", 60, 10, 600)
SSO_DISCOVERY_CACHE_SECONDS = _env_int("TEAM_LOOP_SSO_DISCOVERY_CACHE_SECONDS", 300, 0, 3600)

DEFAULT_SETTINGS = json.loads(Path(__file__).with_name("default_settings.json").read_text(encoding="utf-8"))

MONTHLY_RECURRENCE_VALUES = {"first", "second", "third", "fourth", "penultimate", "last"}
TEAM_REACTIONS = ["+1", "👍", "👏", "😊", "🎉", "收到", "辛苦了", "已跟进"]
TEAM_POST_CATEGORIES = {"general", "field", "retrospective", "roast", "announcement"}
TEAM_POST_STATUSES = {"open", "resolved"}
TEAM_MOMENT_CATEGORIES = {"milestone", "delivery", "honor", "growth", "team"}
TEAM_MOMENT_IMAGE_TYPES = {
    "image/jpeg": (b"\xff\xd8\xff", ".jpg"),
    "image/png": (b"\x89PNG\r\n\x1a\n", ".png"),
    "image/webp": (b"RIFF", ".webp"),
}
TEAM_MOMENT_MAX_IMAGES = 6
TEAM_MOMENT_MAX_IMAGE_BYTES = 5 * 1024 * 1024

MODULE_CATALOG = json.loads(Path(__file__).with_name("module_catalog.json").read_text(encoding="utf-8"))
MODULE_KEYS = {item["key"] for item in MODULE_CATALOG}
PERMISSION_ACTIONS = ("view", "create", "edit", "delete")
PARTICIPATION_SCOPES = {
    "members": ("include_in_members", "团队成员"),
    "morning": ("include_in_morning", "早例会跟踪"),
    "rules": ("include_in_rules", "红黑榜名单"),
    "thanks": ("include_in_thanks", "Thank You 名单"),
}
DEFAULT_USER_TYPE_KEY = "default"
GUEST_USER_TYPE_KEY = "guest"
LEGACY_GUEST_MODULES = {"members", "shifts", "rules", "thanks", "links"}
SYSTEM_USER_TYPES = [
    (DEFAULT_USER_TYPE_KEY, "默认用户类型", "管理员可修改名称和权限，也可以在迁移用户后删除。", 10, 0),
    (GUEST_USER_TYPE_KEY, "访客 / 待分类", "未登录访问与待管理员分类的 SSO 账号共用的只读权限模板。", 9999, 1),
]
INITIAL_TYPE_OPERATIONS = {
    DEFAULT_USER_TYPE_KEY: {
        "members": (1, 1, 1, 1),
        "moments": (1, 1, 1, 1),
        "dashboard": (1, 0, 0, 0),
        "archive": (1, 0, 0, 0),
        "morning": (1, 1, 1, 1),
        "processes": (1, 1, 1, 1),
        "releases": (1, 0, 0, 0),
        "meetings": (1, 1, 1, 0),
        "shifts": (1, 0, 0, 0),
        "rules": (1, 0, 0, 0),
        "thanks": (1, 1, 1, 1),
        "links": (1, 1, 1, 1),
    },
    GUEST_USER_TYPE_KEY: {
        module: (1, 0, 0, 0) for module in LEGACY_GUEST_MODULES
    },
}
MORNING_STATUSES = {"todo", "doing", "risk", "done"}
MORNING_PRIORITIES = {"low", "normal", "high"}
ORG_VISIBILITY_MODES = {"all", "subtree", "unit"}

