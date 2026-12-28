"""One set of natural keys and validation rules for workbooks and ticket feeds."""
from collections import defaultdict
from datetime import datetime, timedelta
import re
from urllib.parse import urlsplit

from .common import AppError
from .release_excel import PLAN, TICKETS, TRUNKS, NODES, FEATURES, ROUTES, SRS, ISSUES, SHEETS, MAX_ROWS

METHODS = ("UT", "IT", "台架验证", "整机验证")
VERIFY = ("未验证", "验证中", "已验证")
DELIVER = ("未交付", "已交付")
FEED_FIELDS = {
    "source": "来源", "number": "编号", "feature": "特性编号", "revision": "子系统节点",
    "trunk": "目标主干", "node": "目标节点", "strategy": "验证策略", "verification": "验证状态",
    "verifiedAt": "验证节点", "delivery": "交付状态", "deliveredAt": "交付节点", "evidence": "证据链接",
}


def feed_rows(data):
    result = {SRS: [], ISSUES: []}
    if not isinstance(data, dict) or not data or set(data) - {"sr", "issues", "merges"}:
        raise AppError(400, "请提供 sr、issues 或 merges 数组")
    if "merges" in data:
        merges = data["merges"]
        if not isinstance(merges, list) or len(merges) > MAX_ROWS:
            raise AppError(400, "merges 需要分批提交数组")
        result[ROUTES] = []
        fields = {"feature": "特性编号", "revision": "子系统节点", "trunk": "目标主干",
                  "node": "目标节点", "merged": "实际合入"}
        for line, item in enumerate(merges, 1):
            if (not isinstance(item, dict) or item.keys() != fields.keys()
                    or any(not isinstance(v, str) or not v.strip() for v in item.values())):
                raise AppError(400, f"merges 第 {line} 行需指定特性、子系统节点、主干、目标节点和实际合入时间")
            result[ROUTES].append((line, {fields[k]: v.strip() for k, v in item.items()}))
    for kind, sheet in (("sr", SRS), ("issues", ISSUES)):
        records = data.get(kind, [])
        if not isinstance(records, list) or len(records) > MAX_ROWS // 2:
            raise AppError(400, f"{kind} 需要分批提交数组")
        mapping = dict(FEED_FIELDS, title="描述" if sheet == SRS else "标题",
                       progress="进展" if sheet == SRS else "状态")
        for n, row in enumerate(records, 1):
            if not isinstance(row, dict) or any(mapping.get(k) not in SHEETS[sheet].split()
                                                or not isinstance(v, (str, int, type(None))) for k, v in row.items()):
                raise AppError(400, f"{sheet} 第 {n} 行：字段不匹配")
            result[sheet].append((n, {mapping[k]: str(v).strip() for k, v in row.items() if v is not None}))
    if sum(map(len, result.values())) > MAX_ROWS:
        raise AppError(400, "数据量过大，请分批导入")
    return result


def methods(conn, org):
    return [*METHODS, *(r[0] for r in conn.execute("SELECT name FROM rel_strategy WHERE org=? ORDER BY id", (org,)))]


def preset_rows(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
        raise AppError(400, "请填写版本排期")
    result = []
    for line, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or row.keys() - {"node_id"} != {"version", "time", "feature"}
                or not isinstance(row["version"], str) or not isinstance(row["time"], str)
                or type(row["feature"]) is not bool or ("node_id" in row and
                    (row["feature"] or type(row["node_id"]) is not int or not 0 < row["node_id"] < 2**63))):
            raise AppError(400, f"第 {line} 行的版本格式不正确")
        name = row["version"].strip()
        result.append((line, {"版本号": (" " if row["feature"] else "") + name, "转测时间": row["time"].strip()}))
        if "node_id" in row:
            result[-1][1]["node_id"] = row["node_id"]
    return {PLAN: result}


def qualified(value):
    """Split only the explicit 'code / version' notation, not Git branch paths."""
    code, _, version = value.rpartition(" / ")
    return code.strip() or None, version.strip()


class InvalidRow(Exception):
    pass


def check_link(record, allowed, route):
    if record.get("strategy"):
        for item in record["strategy"].split("+"):
            if item not in allowed:
                raise InvalidRow("验证策略", f"未知策略 {item}，请先维护验证策略")
    if record.get("verification") not in (None, *VERIFY):
        raise InvalidRow("验证状态", "请填写未验证、验证中或已验证")
    if record.get("delivery") not in (None, *DELIVER):
        raise InvalidRow("交付状态", "请填写未交付或已交付")
    if record.get("verification") in VERIFY[1:] and not record.get("verified_at"):
        raise InvalidRow("验证节点", "必须指定验证节点")
    if record.get("delivery") == "已交付":
        if not route["confirmed"]:
            raise InvalidRow("交付状态", "该特性尚未确认随包")
        if not record.get("delivered_at"):
            raise InvalidRow("交付节点", "必须填写目标节点")
    if record.get("delivered_at") and record["delivered_at"] != route["target"]:
        raise InvalidRow("交付节点", "必须与本条目标节点一致")
    if record.get("evidence"):
        try:
            url = urlsplit(record["evidence"])
            if url.scheme not in ("http", "https") or not url.hostname or url.username or len(record["evidence"]) > 1024:
                raise ValueError
        except ValueError:
            raise InvalidRow("证据链接", "仅支持完整的 HTTP 或 HTTPS 地址") from None


def timestamp(s, field):
    try:
        if re.fullmatch(r"\d{5}(?:\.\d+)?", s):
            value = datetime(1899, 12, 30) + timedelta(seconds=round(float(s) * 86400))
        else:
            value = datetime.fromisoformat(s.replace("/", "-"))
        if value.tzinfo or value.year < 1900:
            raise ValueError
        return value.isoformat(" ", timespec="minutes")
    except (ValueError, OverflowError):
        raise InvalidRow(field, "请填写有效日期，如 2027-01-15") from None


class Importer:
    """Cache natural-key lookups. Preview creates virtual negative ids, never takes a write lock."""
    def __init__(self, conn, org, apply, *, sfds_auto=False):
        self.sfds_auto = sfds_auto
        self.conn, self.org, self.apply = conn, org, apply
        self.cache, self.seen, self.supplied = {}, set(), {}
        # Preview sees virtual records while apply sees its own SQL writes. Resolve
        # both against the same set of earlier rows, including qualified names.
        self.plan_nodes = defaultdict(set)
        self.plan_features = defaultdict(set)
        self.plan_links = defaultdict(set)
        self.bound_intents = {}
        self.ticket_sources = defaultdict(set)
        self.parent = None
        self.first_target = None
        self.allowed = methods(conn, org)
        self.report = dict(created=0, updated=0, unchanged=0, invalid=0, errors=[], changes=[])

    def get(self, table, identity):
        key = (table, tuple(identity.items()))
        if key not in self.cache:
            where = " AND ".join(col+"=?" for col in identity)
            row = self.conn.execute(f"SELECT * FROM rel_{table} WHERE org=? AND {where}",
                                    (self.org, *identity.values())).fetchone()
            self.cache[key] = dict(row) if row else {}
        return self.cache[key]

    def lookup(self, table, field, **fields):
        obj = self.get(table, fields)
        if not obj:
            raise InvalidRow(field, f"找不到对应记录或节点归属不符：{list(fields.values())[-1]}")
        return obj

    def put(self, table, identity, **patch):
        key = (table, tuple(identity.items()))
        old = self.get(table, identity)
        fields = {k: v for k, v in patch.items() if v is not None and v != ""}
        if table in ("ticket", "link"):
            if self.sfds_auto:
                if not old:
                    fields["sfds_auto"] = 1
                elif not old["sfds_auto"]:
                    # Reuse manual records with their original descriptions and local status.
                    return old
            elif old.get("sfds_auto") and (table == "link" or fields):
                fields["sfds_auto"] = 0
        prior = self.supplied.setdefault(key, {})
        if any(k in prior and prior[k] != v for k, v in fields.items()):
            raise InvalidRow("编号" if table == "ticket" else "特性编号", "同一编号的基本信息不一致")
        prior.update(fields)
        if not old:
            data = dict(org=self.org, **identity, **fields)
            if table == "ticket":
                # A later row may supply the optional title for this same ticket.
                data.setdefault("title", identity["number"])
            pk = -len(self.cache)
            if self.apply:
                sql = f"INSERT INTO rel_{table} ({','.join(data)}) VALUES ({','.join('?' for _ in data)})"
                pk = self.conn.execute(sql, list(data.values())).lastrowid
            self.cache[key] = dict(data, id=pk)
            self.change = "created"
        elif any(old.get(k) != v for k, v in fields.items()):
            # A local import/preset overrides only the inherited fields it changes.
            # Selecting an unchanged parent package to add a feature keeps it linked.
            for k, value in list(fields.items()):
                if old.get("follow_"+k) and old.get(k) != value:
                    fields["follow_"+k] = 0
            if self.apply:
                sets = ",".join(k+"=?" for k in fields)
                self.conn.execute(f"UPDATE rel_{table} SET {sets} WHERE id=? AND org=?",
                                  (*fields.values(), old["id"], self.org))
            old.update(fields)
            if self.change != "created":
                self.change = "updated"
        return self.cache[key]

    def unique(self, field, *identity):
        key = (self.sheet, *identity)
        if key in self.seen:
            raise InvalidRow(field, "文件内存在重复编号或关联")
        self.seen.add(key)

    def plan_node(self, version, stamp, trunk=None, feature=None):
        """Resolve the actual trunk and node code, including old independently coded nodes."""
        field = "预计转测版本" if trunk else "主干分支版本号"
        # Only a spaced separator is special. Preserve slashes in ordinary version strings.
        if trunk is None and " / " in version:
            trunk, version = (part.strip() for part in version.split(" / ", 1))
            self.lookup("trunk", field, code=trunk)
        matches = {tuple(row) for row in self.conn.execute("""SELECT trunk,code FROM rel_node
            WHERE org=? AND version=? AND (? IS NULL OR trunk=?) LIMIT 2""",
            (self.org, version, trunk, trunk))}
        if trunk is None:
            matches.update(self.plan_nodes[version])
        if len(matches) > 1 and feature:
            # A known pair can identify one package even when several trunks use V11.
            code, revision = feature
            linked = {tuple(row) for row in self.conn.execute("""SELECT DISTINCT n.trunk,n.code FROM rel_node n
                JOIN rel_route r ON r.org=n.org AND r.target=n.id
                JOIN rel_revision v ON v.org=r.org AND v.id=r.revision
                JOIN rel_feature f ON f.org=v.org AND f.id=v.feature
                WHERE n.org=? AND n.version=? AND (? IS NULL OR n.trunk=?)
                AND v.code=? AND (? IS NULL OR f.code=?) LIMIT 2""",
                (self.org, version, trunk, trunk, revision, code, code))}
            linked.update((t, c) for t, c, f in self.plan_links[version, revision]
                          if (not trunk or trunk == t) and (not code or code == f))
            if len(linked) == 1:
                matches = linked
        if len(matches) > 1:
            if trunk is None:
                raise InvalidRow(field, "多个节点同名，请用「主干编码 / 版本号」区分，或用旧版明细表指定节点")
            raise InvalidRow(field, "该分支有多个同名版本，请用原明细表指定节点编码")
        node_code = version
        if matches:
            trunk, node_code = matches.pop()
        elif trunk is None:
            mains = self.conn.execute("""SELECT code FROM rel_trunk WHERE org=?
                AND (lower(code) IN ('main','master','主线','主干') OR name IN ('主线','主干')) LIMIT 2""",
                (self.org,)).fetchall()
            if len(mains) > 1:
                raise InvalidRow(field, "存在多个主干，请用「主干编码 / 版本号」指定")
            if not mains:
                choices = self.conn.execute("SELECT code FROM rel_trunk WHERE org=? LIMIT 2", (self.org,)).fetchall()
                if len(choices) == 1:
                    mains = choices
            trunk = mains[0]["code"] if mains else "主干"
        key = dict(trunk=trunk, code=node_code)
        node = self.get("node", key)
        if node and node["version"] != version:
            raise InvalidRow(field, "该编号已用于其他版本，请核对原节点编码")
        if (trunk, node_code) in self.plan_nodes[version]:
            if node["test_plan"] != stamp:
                raise InvalidRow("主干转测时间", "同一主干版本的转测时间不一致")
            return node
        if not self.get("trunk", dict(code=trunk)):
            self.put("trunk", dict(code=trunk), name=trunk)
        self.plan_nodes[version].add((trunk, node_code))
        return self.put("node", key, version=version, test_plan=stamp)

    def save_route(self, revision, target, **patch):
        """Bind a branch-only plan once, on the first unambiguous package association."""
        key = dict(revision=revision, target=target["id"])
        if not self.get("route", key):
            branch = dict(revision=revision, trunk=target["trunk"])
            intent = self.get("intent", branch)
            if intent:
                if intent["id"] in self.bound_intents:
                    raise InvalidRow("目标节点", "同一分支有多个目标包，请先为分支计划指定版本")
                self.bound_intents[intent["id"]] = target["id"]
                for field in ("feature_test_plan", "plan", "merged"):
                    if not patch.get(field):
                        patch[field] = intent.get(field)
                if self.apply:
                    self.conn.execute("DELETE FROM rel_intent WHERE org=? AND id=?", (self.org, intent["id"]))
        return self.put("route", key, **patch)

    def plan_feature(self, target, code, version, stamp):
        """Use an existing delivery when possible, without changing its origin or actuals."""
        field = "特性分支版本号"
        # A legacy revision code like D01 can occur under many features. Prefer
        # the one already attached to this package, otherwise require a unique match.
        candidates = self.conn.execute("""SELECT f.code, r.id AS route
            FROM rel_revision v JOIN rel_feature f ON f.org=v.org AND f.id=v.feature
            LEFT JOIN rel_route r ON r.org=v.org AND r.revision=v.id AND r.target=?
            WHERE v.org=? AND v.code=? AND (? IS NULL OR f.code=?)
            ORDER BY r.id IS NULL LIMIT 2""", (target["id"], self.org, version, code, code)).fetchall()
        matches = {row["code"] for row in candidates}
        linked = {row["code"] for row in candidates if row["route"]}
        links = self.plan_links[target["version"], version]
        if code is None:
            matches.update(self.plan_features[version])
            linked.update(f for t, c, f in links if (t, c) == (target["trunk"], target["code"]))
        choices = linked or matches
        if len(choices) > 1:
            raise InvalidRow(field, "多个特性版本同名，请用「特性编号 / 版本号」指定")
        if choices or code:
            code = choices.pop() if choices else code
            feature = self.lookup("feature", field, code=code)
        else:
            if self.get("feature", dict(code=version)):
                raise InvalidRow(field, "版本号与已有特性编号冲突，请用「特性编号 / 版本号」指定")
            feature = self.put("feature", dict(code=version), name=version, branch=version,
                               subsystem="特性分支", origin=target["id"])
        rev = self.put("revision", dict(feature=feature["id"], code=version))
        self.unique(field, target["id"], rev["id"])
        self.save_route(rev["id"], target, feature_test_plan=stamp)
        self.plan_features[version].add(feature["code"])
        links.add((target["trunk"], target["code"], feature["code"]))

    def outline(self, value, time, node_id=None):
        child = value[:1].isspace()
        if not child:
            self.parent = None
        version = value.strip()
        if not version:
            raise InvalidRow("版本号", "不能为空")
        if not time:
            raise InvalidRow("转测时间", "不能为空")
        stamp = timestamp(time, "转测时间")
        if child:
            if self.parent is None:
                raise InvalidRow("版本号", "缩进的特性上方需要一条有效的主干版本")
            self.plan_feature(self.parent, *qualified(version), stamp)
            return f"特性 {version} · {stamp} → {self.parent['trunk']} / {self.parent['version']}"
        if node_id is None:
            target = self.plan_node(version, stamp)
        else:
            # Display versions can repeat even within one trunk. Never re-resolve a selection by label.
            selected = self.conn.execute("SELECT trunk,code,version FROM rel_node WHERE org=? AND id=?",
                                         (self.org, node_id)).fetchone()
            if not selected or version != f"{selected['trunk']} / {selected['version']}":
                raise InvalidRow("版本号", "所选节点与主干或版本不匹配，请重新选择")
            key = dict(trunk=selected["trunk"], code=selected["code"])
            target = self.put("node", key, test_plan=stamp)
        self.unique("版本号", target["id"], None)
        self.parent = target
        if self.first_target is None:
            self.first_target = target["id"]
        return f"主干 {target['trunk']} / {target['version']} · {stamp}"

    def ticket_route(self, version, main):
        code, revision = qualified(version)
        trunk, package = qualified(main)
        rows = self.conn.execute("""SELECT r.id,n.trunk,n.version
            FROM rel_revision v JOIN rel_feature f ON f.id=v.feature AND f.org=v.org
            JOIN rel_route r ON r.revision=v.id AND r.org=v.org
            JOIN rel_node n ON n.id=r.target AND n.org=r.org
            WHERE v.org=? AND v.code=? AND (? IS NULL OR f.code=?)
            AND (?='' OR n.version=?) AND (? IS NULL OR n.trunk=?) LIMIT 2""",
            (self.org, revision, code, code, package, package, trunk, trunk)).fetchall()
        if not rows:
            raise InvalidRow("特性版本号", "找不到对应的特性和目标包，请先预设或导入版本")
        if len(rows) > 1:
            raise InvalidRow("主干版本号", "有多个关联，请补充主干版本号，同名时用「编码 / 版本号」区分")
        return rows[0]

    def ticket_link(self, route, kind, number, title):
        # Preserve the original source and verification history of known tickets.
        source, sep, value = number.partition(" / ")
        if sep:
            source, number = source.strip(), value.strip()
        else:
            matches = {r[0] for r in self.conn.execute(
                "SELECT source FROM rel_ticket WHERE org=? AND kind=? AND number=? LIMIT 2",
                (self.org, kind, number))}
            matches.update(self.ticket_sources[kind, number])
            if len(matches) > 1:
                raise InvalidRow("SR编号" if kind == "sr" else "问题单号", "存在多个来源，请用「来源 / 编号」区分")
            source = matches.pop() if matches else ("研发" if kind == "sr" else "DTS")
        self.ticket_sources[kind, number].add(source)
        key = dict(kind=kind, source=source, number=number)
        ticket = self.put("ticket", key, title=title)
        return self.put("link", dict(ticket=ticket["id"], route=route))["id"]

    def link_tickets(self, val):
        version = val("特性版本号")
        sr, issue = val("SR编号", False), val("问题单号", False)
        if not (sr or issue):
            raise InvalidRow("SR编号", "请至少填写一个 SR 编号或问题单号")
        sr_title, issue_title = val("SR描述", False), val("问题单标题", False)
        if (sr_title and not sr) or (issue_title and not issue):
            raise InvalidRow("SR编号" if not sr else "问题单号", "填写描述或标题时请同时填写编号")
        route = self.ticket_route(version, val("主干版本号", False))
        sr_link = self.ticket_link(route["id"], "sr", sr, sr_title) if sr else None
        issue_link = self.ticket_link(route["id"], "issue", issue, issue_title) if issue else None
        self.unique("工单关联", route["id"], sr_link, issue_link)
        if sr_link and issue_link:
            self.put("pair", dict(sr_link=sr_link, issue_link=issue_link))
        tickets = " ↔ ".join(n for n in (sr, issue) if n)
        return f"{tickets} → {version} · {route['trunk']} / {route['version']}"

    def process(self, sheet, row):
        def val(field, required=True):
            s = row.get(field, "")
            if required and not s:
                raise InvalidRow(field, "不能为空")
            limit = 1024 if field in ("描述", "证据链接", "标题", "SR描述", "问题单标题") else 160
            parts = s.strip().split(" / ", 1) if field in ("版本号", "特性版本号", "主干版本号") else (s,)
            if any(len(part) > limit for part in parts):
                raise InvalidRow(field, "内容过长")
            return s

        def date(field):
            return timestamp(row[field], field) if val(field, False) else None

        def flag(field, default):
            value = val(field, False)
            if not value:
                return default
            if value not in ("是", "否", "1", "0"):
                raise InvalidRow(field, "请填写是或否")
            return int(value in ("是", "1"))

        def node(t, n):
            return self.lookup("node", n, trunk=val(t), code=val(n))

        if sheet == TICKETS:
            return self.link_tickets(val)
        if sheet == PLAN:
            if "版本号" in row:
                return self.outline(val("版本号", False), val("转测时间", False), row.get("node_id"))
            if "版本分支" in row:
                trunk, version = val("版本分支"), val("预计转测版本")
                stamp = timestamp(val("预计转测时间"), "预计转测时间")
                self.unique("预计转测版本", trunk, version)
                self.plan_node(version, stamp, trunk)
                return f"{trunk} / {version} · {stamp}"
            version = val("主干分支版本号")
            stamp = timestamp(val("主干转测时间"), "主干转测时间")
            feature = val("特性分支版本号", bool(row.get("特性转测时间")))
            feature_stamp = timestamp(val("特性转测时间"), "特性转测时间") if feature else None
            ref = qualified(feature) if feature else None
            target = self.plan_node(version, stamp, feature=ref)
            label = f"{target['trunk']} / {target['version']} · {stamp}"
            if ref:
                self.plan_feature(target, *ref, feature_stamp)
                return f"{label}　关联 {feature} · {feature_stamp}"
            self.unique("主干分支版本号", target["id"], None)
            return label

        if sheet == TRUNKS:
            code = val("主干编码")
            self.unique("主干编码", code)
            self.put("trunk", dict(code=code), name=val("主干名称", not self.get("trunk", dict(code=code))))
            return code
        if sheet == NODES:
            trunk, code = val("主干编码"), val("节点编码")
            self.unique("节点编码", trunk, code)
            self.lookup("trunk", "主干编码", code=trunk)
            key = dict(trunk=trunk, code=code)
            old = self.get("node", key)
            plan, actual = date("计划出包"), date("实际出包")
            transfer, tested = date("计划转测"), date("实际转测")
            if not (plan or actual or transfer or tested or old):
                raise InvalidRow("计划转测", "请填写转测或出包时间")
            self.put("node", key, version=val("版本号", not old), pack_plan=plan, packed=actual,
                     test_plan=transfer, tested=tested, status=val("状态", False))
            return f"{trunk} / {code}"
        if sheet == FEATURES:
            code, revision = val("特性编号"), val("子系统节点")
            self.unique("子系统节点", code, revision)
            new = not self.get("feature", dict(code=code))
            origin = node("来源主干", "来源节点")["id"] if new or row.get("来源主干") or row.get("来源节点") else None
            forked = date("实际拉出")
            if forked and not new and self.conn.execute("""SELECT 1 FROM rel_revision v JOIN rel_route r
                    ON r.revision=v.id AND r.org=v.org WHERE v.org=?1 AND v.feature=?2 AND r.merged<substr(?3,1,10)
                    UNION ALL SELECT 1 FROM rel_revision v JOIN rel_intent i ON i.revision=v.id AND i.org=v.org
                    WHERE v.org=?1 AND v.feature=?2 AND i.merged<substr(?3,1,10) LIMIT 1""",
                    (self.org, self.get("feature", dict(code=code))["id"], forked)).fetchone():
                raise InvalidRow("实际拉出", "不能晚于已有的实际合入时间")
            f = self.put("feature", dict(code=code), name=val("特性名称", new), subsystem=val("子系统", new),
                         branch=val("分支名", new), origin=origin, forked_at=forked)
            self.put("revision", dict(feature=f["id"], code=revision))
            return f"{code} / {revision}"
        if sheet in (SRS, ISSUES):
            number, source = val("编号"), val("来源")
            key = dict(kind="sr" if sheet == SRS else "issue", source=source, number=number)
            old = self.get("ticket", key)
            ticket = self.put("ticket", key, title=val("描述" if sheet == SRS else "标题", not old),
                              progress=val("进展" if sheet == SRS else "状态", False))
            if not any(row.get(k) for k in ("特性编号", "子系统节点", "目标主干", "目标节点")):
                if not old or any(row.get(k) for k in SHEETS[SRS].split()[8:]):
                    raise InvalidRow("特性编号", "新增或更新验证交付时须定位特性及目标")
                self.unique("编号", source, number)
                return number

        code = val("特性编号")
        f = self.lookup("feature", "特性编号", code=code)
        if sheet != ROUTES and not any(row.get(k) for k in ("子系统节点", "目标主干", "目标节点")):
            candidates = self.conn.execute("""SELECT r.* FROM rel_route r JOIN rel_revision v ON v.id=r.revision
                WHERE r.org=? AND v.feature=? LIMIT 2""", (self.org, f["id"])).fetchall()
            if len(candidates) != 1 or self.has_routes:
                raise InvalidRow("目标节点", "多个或未知目标，请指定子系统节点、目标主干及节点")
            route = dict(candidates[0])
            trunk = self.conn.execute("SELECT trunk FROM rel_node WHERE id=?", (route["target"],)).fetchone()[0]
        else:
            rev = self.lookup("revision", "子系统节点", feature=f["id"], code=val("子系统节点"))
            target = node("目标主干", "目标节点")
            trunk = target["trunk"]
            key = dict(revision=rev["id"], target=target["id"])
            if sheet == ROUTES:
                self.unique("目标节点", *key.values())
                old = self.get("route", key)
                merged = date("实际合入") or old.get("merged")
                if merged and f.get("forked_at") and merged[:10] < f["forked_at"][:10]:
                    raise InvalidRow("实际合入", "不能早于特性拉出时间")
                confirmed = flag("确认随包", old.get("confirmed", 0))
                if confirmed and not (merged and target.get("packed")):
                    raise InvalidRow("确认随包", "需要实际合入时间与实际出包时间")
                if not confirmed and old.get("confirmed") and self.conn.execute(
                    "SELECT 1 FROM rel_link WHERE route=? AND delivery='已交付'", (old["id"],)
                ).fetchone():
                    raise InvalidRow("确认随包", "请先核对并撤回已交付记录")
                self.save_route(rev["id"], target, plan=date("计划合入"), merged=merged, confirmed=confirmed,
                                planned=flag("计划带入", old.get("planned", 1)))
                return f"{code} / {rev['code']} → {trunk} / {target['code']}"
            route = self.lookup("route", "目标节点", **key)
        self.unique("编号", ticket["id"], route["id"])
        key = dict(ticket=ticket["id"], route=route["id"])
        patch = {}
        if sheet == SRS:
            for field, attr in (("验证状态", "verification"), ("交付状态", "delivery"), ("证据链接", "evidence")):
                if val(field, False):
                    patch[attr] = row[field]
            if val("验证策略", False):
                patch["strategy"] = "+".join(dict.fromkeys(x.strip() for x in re.split(r"[+,，、]", row["验证策略"])))
            for field, attr in (("验证节点", "verified_at"), ("交付节点", "delivered_at")):
                if val(field, False):
                    patch[attr] = self.lookup("node", field, trunk=trunk, code=row[field])["id"]
            check_link({**self.get("link", key), **patch}, self.allowed, route)
        self.put("link", key, **patch)
        return f"{number} / {code} / {trunk}"

    def run(self, sheets):
        self.has_routes = bool(sheets.get(ROUTES))
        for sheet in SHEETS:
            self.sheet = sheet
            for line, row in sheets.get(sheet, []):
                self.change = "unchanged"
                try:
                    label = self.process(sheet, row)
                    self.report[self.change] += 1
                    if self.change != "unchanged" and len(self.report["changes"]) < 50:
                        self.report["changes"].append([sheet, line, label, self.change])
                except InvalidRow as exc:
                    self.report["invalid"] += 1
                    if len(self.report["errors"]) < 100:
                        field, message = exc.args
                        if sheet == PLAN and "版本号" in row:
                            field = "转测时间" if "时间" in field else "版本号"
                        self.report["errors"].append([sheet, line, field, message])
        return self.report
