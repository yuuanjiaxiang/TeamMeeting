from contextlib import closing
from tempfile import TemporaryDirectory

from ..permissions import *
from ..atlas_access import is_root as atlas_root, protect_identities


class SystemHandlerMixin:
    def list_recycle_bin(self):
        self.require_admin()
        with connect() as conn:
            items = rows_to_list(
                conn.execute(
                    """
                    SELECT r.*, u.display_name AS deleted_by_name
                    FROM recycle_bin r
                    LEFT JOIN users u ON u.id=r.deleted_by
                    WHERE r.status='deleted'
                    ORDER BY r.deleted_at DESC, r.id DESC
                    """
                ).fetchall()
            )
        labels = {
            "user": "用户",
            "link": "常用链接",
            "team_post": "讨论主题",
            "team_reply": "团队回复",
            "meeting_item": "会议议题",
            "team_moment": "团队时刻",
        }
        for item in items:
            item["entity_label"] = labels.get(item["entity_type"], item["entity_type"])
            try:
                item["payload"] = json.loads(item.get("payload") or "{}")
            except json.JSONDecodeError:
                item["payload"] = {}
            item["can_purge"] = item["entity_type"] != "user"
        return items

    def restore_recycle_item(self, recycle_id):
        admin = self.require_admin()
        with connect() as conn:
            item = conn.execute(
                "SELECT * FROM recycle_bin WHERE id=? AND status='deleted'",
                (recycle_id,),
            ).fetchone()
            if not item:
                raise AppError(404, "回收站记录不存在")
            payload = json.loads(item["payload"] or "{}")
            entity_type = item["entity_type"]
            if entity_type == "link":
                conn.execute("UPDATE links SET deleted_at=NULL, deleted_by=NULL WHERE id=?", (item["entity_id"],))
            elif entity_type == "meeting_item":
                conn.execute("UPDATE meeting_items SET deleted_at=NULL, deleted_by=NULL WHERE id=?", (item["entity_id"],))
            elif entity_type == "team_post":
                conn.execute("UPDATE team_posts SET deleted_at=NULL, deleted_by=NULL WHERE id=?", (item["entity_id"],))
            elif entity_type == "team_reply":
                reply_ids = [int(value) for value in payload.get("reply_ids") or [item["entity_id"]]]
                placeholders = ",".join("?" for _ in reply_ids)
                conn.execute(
                    f"UPDATE team_post_replies SET deleted_at=NULL, deleted_by=NULL WHERE id IN ({placeholders})",
                    reply_ids,
                )
            elif entity_type == "team_moment":
                conn.execute("UPDATE team_moments SET deleted_at=NULL, deleted_by=NULL WHERE id=?", (item["entity_id"],))
            elif entity_type == "user":
                protect_identities(conn, admin, [item["entity_id"]])
                conn.execute("UPDATE users SET active=1 WHERE id=?", (item["entity_id"],))
                conn.execute("UPDATE members SET active=1 WHERE user_id=?", (item["entity_id"],))
            else:
                raise AppError(400, "该类型暂不支持恢复")
            conn.execute(
                "UPDATE recycle_bin SET status='restored', resolved_by=?, resolved_at=? WHERE id=?",
                (admin["id"], now_iso(), recycle_id),
            )
            write_audit(conn, admin, "recycle.restore", entity_type, item["entity_id"], "回收站内容已恢复", {"recycle_id": recycle_id}, self.client_address[0])
        return {"message": "内容已恢复", "items": self.list_recycle_bin()}

    def purge_recycle_item(self, recycle_id):
        admin = self.require_admin()
        with connect() as conn:
            item = conn.execute(
                "SELECT * FROM recycle_bin WHERE id=? AND status='deleted'",
                (recycle_id,),
            ).fetchone()
            if not item:
                raise AppError(404, "回收站记录不存在")
            if item["entity_type"] == "user":
                raise AppError(400, "用户历史记录需要保留，只能停用或恢复账号")
            payload = json.loads(item["payload"] or "{}")
            if item["entity_type"] == "link":
                conn.execute("DELETE FROM links WHERE id=?", (item["entity_id"],))
            elif item["entity_type"] == "meeting_item":
                conn.execute("DELETE FROM meeting_items WHERE id=?", (item["entity_id"],))
            elif item["entity_type"] == "team_post":
                conn.execute("DELETE FROM team_posts WHERE id=?", (item["entity_id"],))
            elif item["entity_type"] == "team_reply":
                reply_ids = [int(value) for value in payload.get("reply_ids") or [item["entity_id"]]]
                placeholders = ",".join("?" for _ in reply_ids)
                conn.execute(f"DELETE FROM team_reply_reactions WHERE reply_id IN ({placeholders})", reply_ids)
                conn.execute(f"DELETE FROM team_post_replies WHERE id IN ({placeholders})", reply_ids)
            elif item["entity_type"] == "team_moment":
                conn.execute("DELETE FROM team_moments WHERE id=?", (item["entity_id"],))
            else:
                raise AppError(400, "该类型暂不支持彻底删除")
            conn.execute(
                "UPDATE recycle_bin SET status='purged', resolved_by=?, resolved_at=? WHERE id=?",
                (admin["id"], now_iso(), recycle_id),
            )
            write_audit(conn, admin, "recycle.purge", item["entity_type"], item["entity_id"], "回收站内容已彻底删除", {"recycle_id": recycle_id}, self.client_address[0])
        return {"message": "内容已彻底删除", "items": self.list_recycle_bin()}

    def can_view_module(self, user, module_key):
        try:
            self.require_module(user, module_key, "view")
            return True
        except AppError:
            return False

    def archive_source(self, conn, user, kind):
        sql = (Path(__file__).parents[1] / "archive.sql").read_text(encoding="utf-8")
        scope = self.organization_context(conn, user)
        allowed = [module for module in ("meetings", "members", "moments", "morning")
                   if self.can_view_module(user, module)]
        return sql, [json.dumps(scope["visible_ids"]), json.dumps(scope["ancestor_ids"]),
                     (scope["selected"] or {}).get("id"), json.dumps(allowed), kind]

    def archive_years(self, user):
        years = {}
        with connect() as conn:
            sql, args = self.archive_source(conn, user, "all")
            for row in conn.execute(sql + """
                SELECT substr(date,1,4) AS year,type,type_label,count(*) AS n FROM archive
                WHERE date GLOB '[0-9][0-9][0-9][0-9]*' GROUP BY year,type ORDER BY year DESC
            """, args):
                year = row["year"]
                bucket = years.setdefault(year, {"year": year, "total": 0, "types": {}})
                bucket["types"][row["type"]] = {"label": row["type_label"], "count": row["n"]}
                bucket["total"] += row["n"]
        return {"years": list(years.values())}

    def search_archive(self, user, query):
        keyword = (query.get("keyword") or [""])[0].strip()
        year = (query.get("year") or [""])[0].strip()
        kind = (query.get("type") or ["all"])[0].strip()
        try:
            limit = min(80, max(10, int((query.get("limit") or ["40"])[0] or 40)))
        except ValueError:
            limit = 40
        if len(keyword) > 80:
            raise AppError(400, "搜索关键词最多 80 个字符")
        if year and not re.fullmatch(r"[0-9]{4}", year):
            raise AppError(400, "年份格式不正确")
        if kind not in {"meetings", "meeting_items", "team_posts", "team_replies", "moments", "morning"}:
            kind = "all"
        with connect() as conn:
            sql, args = self.archive_source(conn, user, kind)
            results = rows_to_list(conn.execute(sql + """
                SELECT type,type_label,id,title,substr(body,1,500) AS body,date,owner,module FROM archive
                WHERE (?6='' OR substr(date,1,4)=?6) AND (?7='' OR instr(lower(title||' '||body||' '||owner),lower(?7))>0)
                ORDER BY date DESC,id DESC LIMIT ?8
            """, [*args, year, keyword, limit]).fetchall())
        return {"results": results, "keyword": keyword, "year": year, "type": kind}

    def backup_path_from_payload(self):
        data = read_json(self)
        filename = (data.get("filename") or "").strip()
        if not filename or "/" in filename or "\\" in filename or not filename.endswith(".db"):
            raise AppError(400, "备份文件名不合法")
        file_path = BACKUP_DIR / filename
        if file_path.is_symlink() or not file_path.is_file() or file_path.samefile(DB_PATH):
            raise AppError(404, "备份文件不存在")
        return filename, file_path

    def inspect_backup_file(self, file_path):
        required_tables = json.loads((Path(__file__).parents[1] / "schema_columns.json").read_text(encoding="utf-8"))
        try:
            with closing(sqlite3.connect(file_path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                quick_check = conn.execute("PRAGMA integrity_check").fetchone()[0]
                if quick_check != "ok":
                    return False, f"完整性检查失败：{quick_check}", {}
                tables = {
                    row["name"]
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                missing = [table for table in required_tables if table not in tables]
                if missing:
                    return False, f"缺少关键表：{', '.join(missing)}", {}
                for name, columns in required_tables.items():
                    actual = {r[1] for r in conn.execute("SELECT * FROM pragma_table_info(?)", (name,))}
                    if not actual.issuperset(columns):
                        return False, f"数据表字段不完整 {name}", {}
                if conn.execute("PRAGMA foreign_key_check").fetchone():
                    return False, "备份存在失效的外键关联", {}
                if not conn.execute("SELECT 1 FROM atlas_authority a JOIN users u ON a.user_id=u.id WHERE a.singleton=1 AND u.active=1 AND u.role='admin'").fetchone():
                    return False, "根管理员不可用", {}
                counts = {
                    table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    for table in required_tables
                }
                return True, "备份可正常打开，关键表完整", counts
        except sqlite3.Error as exc:
            return False, f"备份无法读取：{exc}", {}

    def update_backup_check_result(self, filename, ok, message, extra=None):
        file_path = BACKUP_DIR / filename
        size = file_path.stat().st_size if file_path.exists() else 0
        with connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO backups(filename, size_bytes, kind, created_at)
                VALUES(?,?,?,?)
                """,
                (filename, size, "manual", now_iso()),
            )
            conn.execute(
                """
                UPDATE backups
                SET verify_status=?, verified_at=?, verify_message=?
                WHERE filename=?
                """,
                ("ok" if ok else "failed", now_iso(), message, filename),
            )

    def verify_backup(self):
        admin = self.require_admin()
        filename, file_path = self.backup_path_from_payload()
        ok, message, counts = self.inspect_backup_file(file_path)
        self.update_backup_check_result(filename, ok, message, counts)
        with connect() as conn:
            write_audit(
                conn,
                admin,
                "backup.verify",
                "backup",
                None,
                "备份校验通过" if ok else "备份校验失败",
                {"filename": filename, "message": message, "counts": counts},
                self.client_address[0],
            )
        return {"ok": ok, "message": message, "counts": counts, "backups": self.list_backups()}

    def restore_backup(self):
        admin = self.require_atlas_root()
        filename, file_path = self.backup_path_from_payload()
        with TemporaryDirectory(dir=BACKUP_DIR) as folder:
            staged = Path(folder) / "restore.db"
            try:
                with closing(sqlite3.connect(file_path.resolve().as_uri() + "?mode=ro", uri=True)) as source, closing(sqlite3.connect(staged)) as dest:
                    source.backup(dest)
            except sqlite3.Error as exc:
                raise AppError(400, "备份无法读取，已取消恢复") from exc
            return self._restore_staged(staged, filename, file_path, admin)

    def _restore_staged(self, staged, filename, file_path, admin):
        ok, message, counts = self.inspect_backup_file(staged)
        self.update_backup_check_result(filename, ok, message, counts)
        if not ok:
            raise AppError(400, f"备份校验未通过，已取消恢复：{message}")
        with closing(sqlite3.connect(staged)) as copy, copy:
            if not copy.execute("SELECT 1 FROM atlas_authority WHERE singleton=1 AND user_id=?", (admin["id"],)).fetchone():
                raise AppError(400, "备份的根管理员与当前账号不一致")
            copy.execute("UPDATE auth_sessions SET revoked_at=? WHERE revoked_at IS NULL", (now_iso(),))
            copy.execute("DELETE FROM sso_login_states")
        pre_restore = create_database_backup(kind="manual", user_id=admin["id"])
        if not pre_restore:
            raise AppError(500, "恢复前备份未生成，已取消恢复")
        try:
            with closing(sqlite3.connect(staged.resolve().as_uri() + "?mode=ro", uri=True)) as source, closing(sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=rw", uri=True)) as dest:
                source.backup(dest)
            restore_message = f"已恢复到备份 {filename}；恢复前备份：{pre_restore['filename'] if pre_restore else '未生成'}"
            with connect() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO backups(filename, size_bytes, kind, created_at, verify_status, verified_at, verify_message)
                    VALUES(?,?,?,?,?,?,?)
                    """,
                    (filename, file_path.stat().st_size, "manual", now_iso(), "ok", now_iso(), message),
                )
                conn.execute(
                    """
                    UPDATE backups
                    SET restored_at=?, restored_by=?, restore_message=?
                    WHERE filename=?
                    """,
                    (now_iso(), admin["id"], restore_message, filename),
                )
                write_audit(
                    conn,
                    admin,
                    "backup.restore",
                    "backup",
                    None,
                    "数据库已按指定备份恢复",
                    {"filename": filename, "pre_restore": pre_restore, "counts": counts},
                    self.client_address[0],
                )
        except Exception as exc:
            with connect() as conn:
                conn.execute(
                    "UPDATE backups SET restore_message=? WHERE filename=?",
                    (f"恢复失败：{exc}", filename),
                )
                write_audit(
                    conn,
                    admin,
                    "backup.restore_failed",
                    "backup",
                    None,
                    "数据库恢复失败",
                    {"filename": filename, "error": str(exc), "pre_restore": pre_restore},
                    self.client_address[0],
                )
            raise AppError(500, f"恢复失败：{exc}") from exc
        # The restore revoked every session, including this request's. Use the
        # authorization already checked before the restore to finish the reply.
        return {"message": restore_message, "backups": self._backup_rows(), "pre_restore": pre_restore}

    def list_settings(self):
        self.require_admin()
        with connect() as conn:
            settings = rows_to_list(
                conn.execute(
                    """
                    SELECT s.*, u.display_name AS updated_by_name
                    FROM system_settings s
                    LEFT JOIN users u ON u.id = s.updated_by
                    ORDER BY s.key
                    """
                ).fetchall()
            )
            for setting in settings:
                if setting["value_type"] != "password":
                    continue
                setting["configured"] = bool(sso_setting(conn, setting["key"]))
                setting["value"] = ""
            return settings

    def public_settings(self):
        keys = (
            "app_brand_name",
            "app_team_name",
            "red_black_show_black_points",
            "red_black_show_black_details",
            "sso_enabled",
            "sso_auto_login",
            "sso_button_label",
        )
        placeholders = ",".join("?" for _ in keys)
        with connect() as conn:
            rows = rows_to_list(
                conn.execute(
                    f"SELECT key, value FROM system_settings WHERE key IN ({placeholders})",
                    keys,
                ).fetchall()
            )
            config = sso_configuration(conn)
        values = {key: value for key, _, value, _, _ in DEFAULT_SETTINGS if key in keys}
        values.update({row["key"]: row["value"] for row in rows})
        values["sso_enabled"] = "1" if config["enabled"] else "0"
        values["sso_auto_login"] = "1" if config["auto_login"] else "0"
        values["sso_button_label"] = config["button_label"]
        values["sso_ready"] = "1" if sso_configuration_ready(config) else "0"
        values["https_required"] = "1" if REQUIRE_HTTPS else "0"
        return values

    def diagnose_sso(self):
        self.require_admin()
        data = read_json(self)
        access_token = str(data.get("access_token") or "").strip()
        if len(access_token) > 16384:
            raise AppError(400, "Access Token 长度异常")
        with connect() as conn:
            config = sso_configuration(conn)
            missing = sso_missing_fields(config)
        result = {
            "enabled": config["enabled"],
            "mode": config["mode"],
            "profile": config["profile"],
            "auto_provision": config["auto_provision"],
            "client_secret_configured": bool(config["client_secret"]),
            "missing": missing,
            "username_claim": config["username_claim"],
            "display_name_claim": config["display_name_claim"],
            "group_claim": config["group_claim"],
            "scopes": config["scopes"],
            "redirect_uri": self.sso_redirect_uri(config) if not missing else (config.get("redirect_uri") or ""),
            "userinfo_checked": False,
            "connection_pool": sso_http_pool_stats(),
        }
        result["warnings"] = []
        if config["mode"] == "manual" and config.get("profile") != "sicarrier" and config["scopes"] != "get_user_info":
            result["warnings"].append(
                "华为云 OneAccess 的 OAuth2 Scope 固定为 get_user_info；当前值不同，请确认身份平台要求"
            )
        if missing:
            result["status"] = "incomplete"
            result["message"] = f"已保存配置仍缺少：{'、'.join(missing)}"
            return result
        discovery = load_oidc_discovery(config, force_refresh=True)
        result["connection_pool"] = sso_http_pool_stats()
        result["status"] = "configured"
        result["message"] = "已保存的 OAuth2 配置完整"
        result["authorization_host"] = urlparse(discovery["authorization_endpoint"]).netloc
        result["token_host"] = urlparse(discovery["token_endpoint"]).netloc
        result["userinfo_host"] = urlparse(discovery["userinfo_endpoint"]).netloc
        if not access_token:
            return result
        claims = fetch_sso_userinfo(discovery, config, access_token, purpose="UserInfo 诊断")
        result["connection_pool"] = sso_http_pool_stats()
        identity_claims = resolve_sso_identity(claims, config)
        available_claims = sorted(str(key) for key in claims.keys())[:40]
        result.update({
            "userinfo_checked": True,
            "available_claims": available_claims,
            "employee_id": identity_claims["employee_id"],
            "display_name": identity_claims["display_name"],
            "username_claim_used": identity_claims["username_claim_used"],
            "display_name_claim_used": identity_claims["display_name_claim_used"],
            "groups": identity_claims["groups"][:20],
        })
        if not identity_claims["employee_id"]:
            result["status"] = "mapping_failed"
            result["message"] = "UserInfo 调用成功，但没有找到可用于匹配账号的工号字段"
            return result
        with connect() as conn:
            matched_org = match_sso_org_unit(conn, identity_claims["groups"])
            existing = conn.execute(
                """
                SELECT id, display_name, username, employee_id, active, auth_source
                FROM users
                WHERE LOWER(employee_id)=LOWER(?)
                LIMIT 1
                """,
                (
                    identity_claims["employee_id"],
                ),
            ).fetchone()
        result["status"] = "matched" if existing else "will_create"
        result["message"] = "已匹配现有系统用户" if existing else (
            "未匹配现有用户，首次 SSO 登录时将创建访客账号"
            if config["auto_provision"]
            else "未匹配现有用户，且自动创建已关闭"
        )
        result["existing_user"] = (
            {
                "id": existing["id"],
                "display_name": existing["display_name"],
                "username": existing["username"],
                "employee_id": existing["employee_id"],
                "active": bool(existing["active"]),
                "auth_source": existing["auth_source"],
            }
            if existing else None
        )
        result["suggested_org"] = (
            {"id": matched_org["id"], "name": matched_org["name"], "path": matched_org["path"]}
            if matched_org else None
        )
        return result

    def update_settings(self):
        admin = self.require_admin()
        data = read_json(self)
        settings = data.get("settings") if isinstance(data.get("settings"), dict) else data
        if not isinstance(settings, dict) or not settings:
            raise AppError(400, "没有可更新配置")
        allowed = {key for key, *_ in DEFAULT_SETTINGS}
        sso_settings_changed = any(str(key).startswith("sso_") for key in settings)
        with connect() as conn:
            for key, value in settings.items():
                if key not in allowed:
                    continue
                row = conn.execute("SELECT value_type,value FROM system_settings WHERE key=?", (key,)).fetchone()
                if not row:
                    continue
                normalized = str(value).strip()
                if row["value_type"] == "password" and not normalized:
                    continue
                if row["value_type"] == "number":
                    try:
                        normalized = str(max(0, int(float(normalized))))
                    except ValueError:
                        raise AppError(400, f"{key} 必须是数字")
                if row["value_type"] == "boolean":
                    normalized = "1" if normalized in ("1", "true", "on", "yes", "启用") else "0"
                if key in ("sso_issuer_url", "sso_redirect_uri", "sso_authorization_url", "sso_token_url", "sso_userinfo_url") and normalized:
                    labels = {
                        "sso_issuer_url": "OIDC Issuer",
                        "sso_redirect_uri": "OIDC 回调地址",
                        "sso_authorization_url": "OAuth2 授权地址",
                        "sso_token_url": "OAuth2 Token 地址",
                        "sso_userinfo_url": "OAuth2 用户信息地址",
                    }
                    validate_sso_url(normalized, labels[key])
                if key == "sso_mode" and normalized not in ("discovery", "manual"):
                    raise AppError(400, "OAuth2 配置方式不正确")
                if key == "sso_profile" and normalized not in ("standard", "sicarrier"):
                    raise AppError(400, "身份平台协议不正确")
                if key == "sso_default_user_type":
                    normalized = GUEST_USER_TYPE_KEY
                if key.startswith("sso_") and normalized != row["value"] and not atlas_root(conn, admin):
                    raise AppError(403, "只有根管理员可以更改登录身份源")
                conn.execute(
                    "UPDATE system_settings SET value=?, updated_by=?, updated_at=? WHERE key=?",
                    (normalized, admin["id"], now_iso(), key),
                )
            config = sso_configuration(conn)
            if config["enabled"]:
                if not sso_configuration_ready(config):
                    if config.get("profile") == "sicarrier":
                        raise AppError(400, f"启用 Sicarrier SSO 前必须配置：{'、'.join(sso_missing_fields(config))}")
                    if config["mode"] == "manual":
                        raise AppError(400, "启用企业 SSO 前必须填写 Client ID 以及三个 OAuth2 服务地址")
                    raise AppError(400, "启用企业 SSO 前必须填写 OIDC Issuer 和 Client ID")
                if config["mode"] == "manual":
                    for key, label in (("authorization_url", "OAuth2 授权地址"), ("token_url", "OAuth2 Token 地址"), ("userinfo_url", "OAuth2 用户信息地址")):
                        validate_sso_url(config[key], label)
                else:
                    validate_sso_url(config["issuer_url"], "OIDC Issuer")
                if config["redirect_uri"]:
                    validate_sso_url(config["redirect_uri"], "OIDC 回调地址")
                if config["auto_provision"] and not conn.execute(
                    "SELECT key FROM user_types WHERE key=? AND active=1",
                    (GUEST_USER_TYPE_KEY,),
                ).fetchone():
                    raise AppError(400, "启用 SSO 自动建号前必须保留访客权限模板")
            write_audit(
                conn,
                admin,
                "settings.update",
                "system_settings",
                None,
                "系统配置已更新",
                {"keys": list(settings.keys())},
                self.client_address[0],
            )
        if sso_settings_changed:
            clear_sso_http_state()
        return {"message": "系统配置已更新", "settings": self.list_settings()}

    def list_audit_logs(self, query):
        self.require_admin()
        limit = 100
        if query.get("limit"):
            try:
                limit = max(20, min(500, int(query["limit"][0])))
            except ValueError:
                limit = 100
        with connect() as conn:
            logs = rows_to_list(
                conn.execute(
                    """
                    SELECT l.*, u.display_name AS actor
                    FROM audit_logs l
                    LEFT JOIN users u ON u.id = l.user_id
                    ORDER BY l.created_at DESC, l.id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            )
        for log in logs:
            try:
                log["metadata"] = json.loads(log.get("metadata") or "{}")
            except json.JSONDecodeError:
                log["metadata"] = {}
        return logs

    def list_backups(self):
        self.require_admin()
        return self._backup_rows()

    def _backup_rows(self):
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        with connect() as conn:
            rows = rows_to_list(
                conn.execute(
                    """
                    SELECT b.*, u.display_name AS creator
                    FROM backups b
                    LEFT JOIN users u ON u.id = b.created_by
                    ORDER BY b.created_at DESC, b.id DESC
                    """
                ).fetchall()
            )
        known = {row["filename"] for row in rows}
        for file_path in sorted(BACKUP_DIR.glob("*.db"), reverse=True):
            if file_path.name not in known:
                rows.append(
                    {
                        "id": None,
                        "filename": file_path.name,
                        "size_bytes": file_path.stat().st_size,
                        "kind": "manual",
                        "creator": "",
                        "created_at": dt.datetime.fromtimestamp(file_path.stat().st_mtime).replace(microsecond=0).isoformat(),
                        "verify_status": "",
                        "verified_at": "",
                        "verify_message": "",
                        "restored_at": "",
                        "restore_message": "",
                    }
                )
        return rows

    def create_manual_backup(self):
        admin = self.require_admin()
        backup = create_database_backup(kind="manual", user_id=admin["id"])
        if not backup:
            raise AppError(500, "备份失败")
        return {"message": "备份已创建", "backup": backup, "backups": self.list_backups()}

