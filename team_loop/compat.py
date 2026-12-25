"""Private stdio adapter for domains still using Python. There is no listener.

A worker handles one request at a time. It owns no session state, cannot select
an operation by Python symbol, and always reuses normal API authorization.
"""
import io
import json
import sys
import traceback
from types import SimpleNamespace
from email.message import Message
from urllib.parse import parse_qs, urlsplit

from .common import AppError
from .database import append_sso_notice
from .handler import Handler
from .sso_http import clear_sso_http_state


class DomainRequest(Handler):
    def __init__(self, request, body):
        self.command = request["method"]
        self.path = request["uri"]
        self.headers = Message()
        for key, value in request["headers"].items():
            self.headers[key] = value
        self.headers["Content-Length"] = str(len(body))
        self.client_address = (request["ip"], 0)
        self.forwarded_https = request["https"]
        self.rfile = io.BytesIO(body)
        self.redirect = None

    def send_redirect(self, location, headers=None):
        self.redirect = (302, {"Location": location, **(headers or {})}, None)

    def dispatch(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if self.command == "GET" and url.path == "/api/me":
            if self.server.sfds_worker:
                self.organization_context_payload(self.current_user())
            return 200, {}, {}
        if self.command == "GET" and url.path in (
            "/api/sso/login", "/api/sso/callback", "/api/auth/oauth/callback"
        ):
            target = self.sso_return_target(url.path, query)
            try:
                self.require_https_transport("企业 SSO 登录")
                if url.path == "/api/sso/login":
                    self.start_sso_login(query)
                else:
                    self.complete_sso_login(query)
            except AppError as exc:
                self.send_redirect(append_sso_notice(target, "sso_error", exc.message))
            except Exception:
                traceback.print_exc()
                self.send_redirect(append_sso_notice(target, "sso_error", "企业 SSO 登录处理失败"))
            return self.redirect
        # Backups and other native-only operations cannot be invoked through
        # path aliases in the compatibility dispatcher.
        if not url.path.startswith("/api/") or url.path.startswith("/api/backups"):
            raise AppError(404, "接口不存在")
        value = self.route_api(self.command, url.path, query)
        return 200, value.pop("_headers", {}) if isinstance(value, dict) else {}, value


def serve():
    from .ha_guard import write_access
    from .config import DB_PATH
    with write_access(DB_PATH):
        _serve()


def _serve():
    source, sink = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr
    from . import sfds_worker
    server = SimpleNamespace(sfds_worker=sfds_worker.start() if "--sfds" in sys.argv else None)
    generation = None
    for line in source:
        request = json.loads(line)
        if generation != request["generation"]:
            clear_sso_http_state()
            generation = request["generation"]
        body = source.read(request["size"])
        if len(body) != request["size"]:
            break
        try:
            handler = DomainRequest(request, body)
            handler.server = server
            status, headers, result = handler.dispatch()
            data = json.dumps(result, ensure_ascii=False, allow_nan=False).encode() if result is not None else b""
        except AppError as exc:
            status, headers, data = exc.status, {}, json.dumps({"error": exc.message}).encode()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            status, headers, data = 400, {}, json.dumps({"error": "请求参数不正确"}).encode()
        except Exception:
            traceback.print_exc()
            status, headers, data = 500, {}, json.dumps({"error": "服务器内部错误"}).encode()
        sink.write((json.dumps([status, headers, len(data)]) + "\n").encode())
        sink.write(data)
        sink.flush()
    if server.sfds_worker:
        server.sfds_worker.close()


if __name__ == "__main__":
    serve()
