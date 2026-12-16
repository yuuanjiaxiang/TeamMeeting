"""One set of natural keys and validation rules for workbooks and ticket feeds."""
from datetime import datetime, timedelta
import re
from urllib.parse import urlsplit

from .common import AppError
from .release_excel import PLAN, TRUNKS, NODES, FEATURES, ROUTES, SRS, ISSUES, SHEETS, MAX_ROWS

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
    if not isinstance(data, dict) or not data or set(data) - {"sr", "issues"}:
        raise AppError(400, "请提供 sr 或 issues 数组")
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
    return result


def methods(conn, org):
    return [*METHODS, *(r[0] for r in conn.execute("SELECT name FROM rel_strategy WHERE org=? ORDER BY id", (org,)))]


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
        raise InvalidRow(field, "时间格式应为 YYYY-MM-DD HH:MM") from None


class Importer:
    """Cache natural-key lookups. Preview creates virtual negative ids, never takes a write lock."""
    def __init__(self, conn, org, apply):
        self.conn, self.org, self.apply = conn, org, apply
        self.cache, self.seen, self.supplied = {}, set(), {}
        self.allowed = methods(conn, org)
        self.report = dict(created=0, updated=0, unchanged=0, invalid=0, errors=[], changes=[])

    def get(self, key):
        field, pairs = key
        if key not in self.cache:
            where = " AND ".join(col+"=?" for col, _ in pairs)
            row = self.conn.execute(f"SELECT * FROM rel_{field} WHERE org=? AND {where}",
                                    (self.org, *(val for _, val in pairs))).fetchone()
            self.cache[key] = dict(row) if row else {}
        return self.cache[key]

    def lookup(self, table, field, **fields):
        obj = self.get((table, tuple(fields.items())))
        if not obj:
            raise InvalidRow(field, f"找不到对应记录或节点归属不符：{list(fields.values())[-1]}")
        return obj

    def put(self, table, identity, **patch):
        key = (table, tuple(identity.items()))
        old = self.get(key)
        fields = {k: v for k, v in patch.items() if v is not None and v != ""}
        prior = self.supplied.setdefault(key, {})
        if any(k in prior and prior[k] != v for k, v in fields.items()):
            raise InvalidRow("编号" if table == "ticket" else "特性编号", "同一编号的基本信息不一致")
        prior.update(fields)
        if not old:
            data = dict(org=self.org, **identity, **fields)
            pk = -len(self.cache)
            if self.apply:
                sql = f"INSERT INTO rel_{table} ({','.join(data)}) VALUES ({','.join('?' for _ in data)})"
                pk = self.conn.execute(sql, list(data.values())).lastrowid
            self.cache[key] = dict(data, id=pk)
            self.change = "created"
        elif any(old.get(k) != v for k, v in fields.items()):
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

    def process(self, sheet, row):
        def val(field, required=True):
            s = row.get(field, "")
            if required and not s:
                raise InvalidRow(field, "不能为空")
            if len(s) > (1024 if field in ("描述", "证据链接", "标题") else 160):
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

        def previous(table, identity):
            return self.get((table, tuple(identity.items())))

        if sheet == PLAN:
            trunk, version = val("版本分支"), val("预计转测版本")
            stamp = timestamp(val("预计转测时间"), "预计转测时间")
            self.unique("预计转测版本", trunk, version)
            # Older imports used an independent node code (e.g. N11 for V11).
            matches = self.conn.execute("""SELECT code FROM rel_node
                WHERE org=? AND trunk=? AND version=? LIMIT 2""", (self.org, trunk, version)).fetchall()
            if len(matches) > 1:
                raise InvalidRow("预计转测版本", "该分支有多个同名版本，请用原明细表指定节点编码")
            key = dict(trunk=trunk, code=matches[0]["code"] if matches else version)
            if not matches and previous("node", key):
                raise InvalidRow("预计转测版本", "该编号已用于其他版本，请核对原节点编码")
            if not previous("trunk", dict(code=trunk)):
                self.put("trunk", dict(code=trunk), name=trunk)
            self.put("node", key, version=version, test_plan=stamp)
            return f"{trunk} / {version} · {stamp}"

        if sheet == TRUNKS:
            code = val("主干编码")
            self.unique("主干编码", code)
            self.put("trunk", dict(code=code), name=val("主干名称", not previous("trunk", dict(code=code))))
            return code
        if sheet == NODES:
            trunk, code = val("主干编码"), val("节点编码")
            self.unique("节点编码", trunk, code)
            self.lookup("trunk", "主干编码", code=trunk)
            key = dict(trunk=trunk, code=code)
            old = previous("node", key)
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
            new = not previous("feature", dict(code=code))
            origin = node("来源主干", "来源节点")["id"] if new or row.get("来源主干") or row.get("来源节点") else None
            f = self.put("feature", dict(code=code), name=val("特性名称", new), subsystem=val("子系统", new),
                         branch=val("分支名", new), origin=origin)
            self.put("revision", dict(feature=f["id"], code=revision))
            return f"{code} / {revision}"
        if sheet in (SRS, ISSUES):
            number, source = val("编号"), val("来源")
            key = dict(kind="sr" if sheet == SRS else "issue", source=source, number=number)
            old = previous("ticket", key)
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
                old = previous("route", key)
                merged = date("实际合入") or old.get("merged")
                confirmed = flag("确认随包", old.get("confirmed", 0))
                if confirmed and not (merged and target.get("packed")):
                    raise InvalidRow("确认随包", "需要实际合入时间与实际出包时间")
                if not confirmed and old.get("confirmed") and self.conn.execute(
                    "SELECT 1 FROM rel_link WHERE route=? AND delivery='已交付'", (old["id"],)
                ).fetchone():
                    raise InvalidRow("确认随包", "请先核对并撤回已交付记录")
                self.put("route", key, plan=date("计划合入"), merged=merged, confirmed=confirmed,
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
            check_link({**previous("link", key), **patch}, self.allowed, route)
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
                        self.report["errors"].append([sheet, line, *exc.args])
        return self.report
