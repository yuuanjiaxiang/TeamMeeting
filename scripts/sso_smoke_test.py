import argparse
import base64
import hashlib
import http.cookiejar
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import HTTPCookieProcessor, Request, build_opener


ROOT = Path(__file__).resolve().parents[1]


class FakeOAuth2Handler(BaseHTTPRequestHandler):
    issuer = ""
    expected_challenge = ""
    employee_id = "E10086"
    subject = "smoke-subject"
    display_name = "SSO 冒烟用户"
    groups = ["SMOKE-MO"]
    profile = "standard"

    def log_message(self, _format, *_args):
        return

    def send_json(self, payload, status=200):
        content = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/.well-known/openid-configuration":
            self.send_json(
                {
                    "issuer": self.issuer,
                    "authorization_endpoint": f"{self.issuer}/authorize",
                    "token_endpoint": f"{self.issuer}/token",
                    "userinfo_endpoint": f"{self.issuer}/userinfo",
                    "token_endpoint_auth_methods_supported": ["none"],
                }
            )
            return
        if parsed.path == "/authorize":
            query = parse_qs(parsed.query)
            if self.profile == "sicarrier":
                if "code_challenge" in query or "code_challenge_method" in query:
                    self.send_json({"error": "pkce_not_supported"}, 400)
                    return
            else:
                if query.get("code_challenge_method") != ["S256"]:
                    self.send_json({"error": "pkce_required"}, 400)
                    return
                self.__class__.expected_challenge = query["code_challenge"][0]
            callback = f"{query['redirect_uri'][0]}?{urlencode({'code': 'smoke-code', 'state': query['state'][0]})}"
            self.send_response(302)
            self.send_header("Location", callback)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if parsed.path == "/userinfo":
            if self.profile == "sicarrier":
                query = parse_qs(parsed.query)
                if (self.headers.get("Authorization") or query.get("access_token") != ["smoke-access-token"]
                    or query.get("scope") != ["base.profile"] or query.get("client_id") != ["team-loop-smoke"]):
                    self.send_json({"errorCode": "TOKEN_MISSING", "errorDesc": "query token required"})
                    return
                self.send_json({"id": self.subject, "employeeNumber": self.employee_id,
                                "displayNameCn": self.display_name, "employeeType": self.groups})
                return
            if self.headers.get("Authorization") != "Bearer smoke-access-token":
                self.send_json({"error": "invalid_token"}, 401)
                return
            self.send_json({"id": self.subject, "userName": self.employee_id, "name": self.display_name, "groups": self.groups})
            return
        self.send_error(404)

    def do_POST(self):
        if urlparse(self.path).path != "/token":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        form = parse_qs(self.rfile.read(length).decode("utf-8"))
        if self.profile == "sicarrier":
            if ("code_verifier" in form or self.headers.get("Authorization")
                or form.get("client_secret") != ["smoke-secret"] or form.get("code") != ["smoke-code"]):
                self.send_json({"error": "invalid_client"}, 400)
                return
            self.send_json({"access_token": "smoke-access-token", "token_type": "Bearer"})
            return
        verifier = form.get("code_verifier", [""])[0]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
        if form.get("code", [""])[0] != "smoke-code" or challenge != self.expected_challenge:
            self.send_json({"error": "invalid_grant"}, 400)
            return
        self.send_json({"access_token": "smoke-access-token", "token_type": "Bearer"})


def start_server(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def main():
    parser = argparse.ArgumentParser(description="Run an isolated OAuth2 SSO integration smoke test")
    parser.add_argument("--environment", choices=("gray", "production"), default="gray")
    parser.add_argument("--profile", choices=("standard", "sicarrier"), default="standard")
    args = parser.parse_args()
    FakeOAuth2Handler.profile = args.profile
    with tempfile.TemporaryDirectory(prefix="team-loop-sso-") as temporary_directory:
        os.environ["TEAM_LOOP_DB_PATH"] = str(Path(temporary_directory) / "sso-smoke.db")
        os.environ["TEAM_LOOP_DATA_DIR"] = temporary_directory
        os.environ["TEAM_LOOP_BACKUP_DIR"] = str(Path(temporary_directory) / "backups")
        os.environ["TEAM_LOOP_ENV"] = args.environment
        os.environ.pop("TEAM_LOOP_REQUIRE_HTTPS", None)
        sys.path.insert(0, str(ROOT))
        import server as app

        oidc_server, oidc_thread = start_server(FakeOAuth2Handler)
        FakeOAuth2Handler.issuer = f"http://127.0.0.1:{oidc_server.server_port}"
        app.init_db()
        app_server, app_thread = start_server(app.Handler)
        app_url = f"http://127.0.0.1:{app_server.server_port}"
        try:
            with app.connect() as conn:
                values = {
                    "sso_enabled": "1",
                    "sso_auto_login": "1",
                    "sso_mode": "manual",
                    "sso_profile": args.profile,
                    "sso_authorization_url": f"{FakeOAuth2Handler.issuer}/authorize",
                    "sso_token_url": f"{FakeOAuth2Handler.issuer}/token",
                    "sso_userinfo_url": f"{FakeOAuth2Handler.issuer}/userinfo",
                    "sso_client_id": "team-loop-smoke",
                    "sso_client_secret": "smoke-secret",
                    "sso_redirect_uri": f"{app_url}/api/sso/callback",
                    "sso_username_claim": "preferred_username",
                    "sso_group_claim": "groups",
                    "sso_auto_provision": "1",
                    "sso_default_user_type": app.DEFAULT_USER_TYPE_KEY,
                }
                if args.profile == "sicarrier":
                    values.update(sso_scopes="base.profile", sso_username_claim="employeeNumber",
                                  sso_display_name_claim="displayNameCn", sso_group_claim="employeeType",
                                  sso_redirect_uri=f"{app_url}/api/auth/oauth/callback")
                for key, value in values.items():
                    conn.execute("UPDATE system_settings SET value=? WHERE key=?", (value, key))
                conn.execute(
                    "UPDATE users SET employee_id='e10086', org_unit_id=(SELECT id FROM org_units WHERE name='MO') WHERE username='user'"
                )
                conn.execute("UPDATE org_units SET sso_groups=? WHERE name='MO'", (json.dumps(["SMOKE-MO"]),))
                conn.execute("UPDATE org_units SET sso_groups=? WHERE name='WS'", (json.dumps(["SMOKE-WS"]),))

            opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
            with opener.open(f"{app_url}/api/me", timeout=15) as response:
                public_profile = json.load(response)
            public_settings = public_profile.get("settings") or {}
            private_keys = {"sso_client_secret", "sso_issuer_url", "sso_authorization_url", "sso_token_url", "sso_userinfo_url"}
            if public_settings.get("sso_ready") != "1" or private_keys.intersection(public_settings):
                raise RuntimeError(f"Unsafe or incomplete public SSO settings: {public_settings}")

            admin_opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
            login_request = Request(
                f"{app_url}/api/login",
                data=json.dumps({"username": "admin", "password": "admin123"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with admin_opener.open(login_request, timeout=15):
                pass
            with admin_opener.open(f"{app_url}/api/settings", timeout=15) as response:
                settings = json.load(response).get("settings") or []
            secret = next((item for item in settings if item.get("key") == "sso_client_secret"), {})
            if secret.get("value") or not secret.get("configured"):
                raise RuntimeError("SSO Client Secret was echoed or not marked as configured")
            expected_labels = {
                "sso_authorization_url": "OAuth2 认证地址",
                "sso_token_url": "Access Token 地址",
                "sso_userinfo_url": "UserInfo 地址",
            }
            actual_labels = {
                item.get("key"): item.get("label")
                for item in settings
                if item.get("key") in expected_labels
            }
            if actual_labels != expected_labels:
                raise RuntimeError(f"SSO endpoint labels were not migrated: {actual_labels}")
            diagnostic_request = Request(
                f"{app_url}/api/sso/diagnose",
                data=json.dumps({"access_token": "smoke-access-token"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with admin_opener.open(diagnostic_request, timeout=15) as response:
                diagnostic = json.load(response)
            if (
                diagnostic.get("status") != "matched"
                or diagnostic.get("employee_id") != "E10086"
                or diagnostic.get("username_claim_used") != ("employeeNumber" if args.profile == "sicarrier" else "userName")
            ):
                raise RuntimeError(f"Huawei-style UserInfo diagnostic failed: {diagnostic}")

            if app.sanitize_sso_return_to("https://evil.example/phish") or app.sanitize_sso_return_to("//evil.example/phish"):
                raise RuntimeError("Unsafe SSO return target was accepted")
            return_to = "/org/ess/mo?view=meetings"
            login_url = f"{app_url}/api/sso/login?{urlencode({'return_to': return_to})}"
            with opener.open(login_url, timeout=15) as response:
                if response.status != 200:
                    raise RuntimeError(f"SSO redirect chain returned HTTP {response.status}")
                completed_url_raw = response.geturl()
                completed_url = urlparse(completed_url_raw)
            completed_query = parse_qs(completed_url.query)
            if completed_url.path != "/org/ess/mo" or completed_query.get("view") != ["meetings"] or completed_query.get("sso") != ["success"]:
                raise RuntimeError(f"SSO return target was not preserved: {completed_url_raw}")
            with opener.open(f"{app_url}/api/me", timeout=15) as response:
                profile = json.load(response)
            user = profile.get("user") or {}
            if user.get("username") != "user" or user.get("employee_id") != "E10086" or user.get("display_name") != "示例成员" or user.get("org_unit_name") != "MO":
                raise RuntimeError(f"Existing employee was not linked: {user}")
            with app.connect() as conn:
                identity = conn.execute(
                    "SELECT employee_id, auth_source, external_subject FROM users WHERE employee_id='E10086'"
                ).fetchone()
                employee_count = conn.execute("SELECT COUNT(*) FROM users WHERE LOWER(employee_id)=LOWER('E10086')").fetchone()[0]
            if not identity or identity["auth_source"] != "oauth2" or bool(identity["external_subject"]) != (args.profile == "standard"):
                raise RuntimeError("OAuth2 employee identity was not persisted")
            if employee_count != 1:
                raise RuntimeError("SSO employee matching created a duplicate user")

            FakeOAuth2Handler.groups = ["SMOKE-WS"]
            if args.profile == "sicarrier":
                FakeOAuth2Handler.subject = "changed-subject-same-employee"
            preserve_opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
            with preserve_opener.open(f"{app_url}/api/sso/login", timeout=15):
                pass
            with preserve_opener.open(f"{app_url}/api/me", timeout=15) as response:
                preserved = (json.load(response).get("user") or {})
            if preserved.get("org_unit_name") != "MO" or preserved.get("suggested_org_unit_name") != "WS":
                raise RuntimeError(f"SSO group change was not held for administrator approval: {preserved}")

            FakeOAuth2Handler.employee_id = "E20002"
            FakeOAuth2Handler.subject = "smoke-subject-new"
            FakeOAuth2Handler.display_name = "自动建号用户"
            FakeOAuth2Handler.groups = ["SMOKE-WS"]
            provision_opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
            with provision_opener.open(f"{app_url}/api/sso/login", timeout=15):
                pass
            with provision_opener.open(f"{app_url}/api/me", timeout=15) as response:
                provisioned_profile = json.load(response)
            provisioned = provisioned_profile.get("user") or {}
            provisioned_permissions = provisioned_profile.get("permissions") or {}
            if (
                provisioned.get("username") != "E20002"
                or provisioned.get("employee_id") != "E20002"
                or provisioned.get("org_unit_name") != "ESS"
                or provisioned.get("suggested_org_unit_name") != "WS"
                or provisioned.get("user_type") != app.GUEST_USER_TYPE_KEY
                or not provisioned.get("classification_pending")
            ):
                raise RuntimeError(f"Automatic SSO provisioning failed: {provisioned}")
            if any(actions.get("create") or actions.get("edit") or actions.get("delete") for actions in (provisioned_permissions.get("operations") or {}).values()):
                raise RuntimeError(f"Pending SSO account received write permissions: {provisioned_permissions}")

            classify_request = Request(
                f"{app_url}/api/users/{provisioned['id']}",
                data=json.dumps({"user_type": app.DEFAULT_USER_TYPE_KEY}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="PATCH",
            )
            with admin_opener.open(classify_request, timeout=15):
                pass
            with provision_opener.open(f"{app_url}/api/me", timeout=15) as response:
                classified = (json.load(response).get("user") or {})
            if classified.get("user_type") != app.DEFAULT_USER_TYPE_KEY or classified.get("classification_pending"):
                raise RuntimeError(f"Administrator classification did not activate the SSO account: {classified}")
            assign_org_request = Request(
                f"{app_url}/api/users/bulk-suggested-org",
                data=json.dumps({"user_ids": [provisioned["id"]]}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="PATCH",
            )
            with admin_opener.open(assign_org_request, timeout=15):
                pass
            with provision_opener.open(f"{app_url}/api/me", timeout=15) as response:
                assigned = (json.load(response).get("user") or {})
            if assigned.get("org_unit_name") != "WS" or assigned.get("suggested_org_unit_id"):
                raise RuntimeError(f"Administrator could not adopt the suggested organization: {assigned}")

            # A matching username is not proof of employee identity.
            FakeOAuth2Handler.employee_id = "user"
            FakeOAuth2Handler.subject = "username-collision"
            collision_opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
            with collision_opener.open(f"{app_url}/api/sso/login", timeout=15) as response:
                response.read()
                error = parse_qs(urlparse(response.geturl()).query).get("sso_error", [""])[0]
            if "用户名冲突" not in error:
                raise RuntimeError(f"Username collision was not rejected: {error}")
            with collision_opener.open(f"{app_url}/api/me", timeout=15) as response:
                if json.load(response).get("user"):
                    raise RuntimeError("Username collision issued a session")
            print(json.dumps({"status": "ok", "profile": args.profile, "linked": user["username"], "provisioned": provisioned["username"], "classified": True, "org_approved": True, "pkce": "disabled" if args.profile == "sicarrier" else "S256"}, ensure_ascii=False))
        finally:
            app_server.shutdown()
            oidc_server.shutdown()
            app_thread.join(timeout=5)
            oidc_thread.join(timeout=5)
            app_server.server_close()
            oidc_server.server_close()


if __name__ == "__main__":
    main()
