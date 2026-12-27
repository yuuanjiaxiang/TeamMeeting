"""Read-only STAR client. No redirects, provider payloads or personal fields leave this layer."""
from http.client import HTTPSConnection, HTTPException
import json
import re

HOST = "star.sicarrier.com"
ROOT = "/sfdsManService/rest/sfds/"
RELATION = "relation/queryRelationReq"
LIST = "querySfdsList"
MAX_BYTES = 8 * 1024**2
DONE = {"完成", "已完成"}
LOGIN_ERROR = "STAR 登录已失效或无权访问，请更新 SSO 登录状态"


class SyncError(Exception):
    """Only fixed, public-safe messages, never an upstream exception or body."""


class ShapeError(SyncError):
    pass


def post(endpoint, body, cookie=None, *, bearer=None, timeout=12):
    if endpoint not in (LIST, RELATION):
        raise SyncError("未知的 STAR 查询")
    if bool(cookie) == bool(bearer):
        raise SyncError("请选择一种 STAR 授权方式")
    auth = {"Authorization": "Bearer "+bearer} if bearer else {"Cookie": cookie}
    conn = HTTPSConnection(HOST, timeout=timeout)
    try:
        conn.request("POST", ROOT + endpoint, body=json.dumps(body).encode(),
                     headers={"Accept": "application/json", "Content-Type": "application/json", **auth})
        response = conn.getresponse()
        if response.status in (401, 403) or 300 <= response.status < 400:
            raise SyncError(LOGIN_ERROR)
        if response.status in (400, 404, 405, 422):
            raise ShapeError("STAR 查询路径或参数不匹配")
        if response.status != 200:
            raise SyncError("STAR 服务请求失败")
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise SyncError("STAR 单次响应过大")
        if raw.lstrip().startswith(b"<"):
            raise SyncError(LOGIN_ERROR)
        result = json.loads(raw)
    except (HTTPException, OSError, ValueError, RecursionError):
        raise SyncError("STAR 连接失败或响应无效") from None
    finally:
        conn.close()
    if not isinstance(result, dict):
        raise SyncError("STAR 响应无效")
    code = str(result.get("code"))
    if code in ("401", "403", "302"):
        raise SyncError(LOGIN_ERROR)
    if code in ("400", "404", "405", "422"):
        raise ShapeError("STAR 查询参数不匹配")
    if code != "200":
        raise SyncError("STAR 查询未成功，请核对接口与登录状态")
    return result.get("data")


def field(value, limit=160, required=False):
    if value is None:
        value = ""
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise ShapeError("STAR 字段类型异常")
    value = str(value).strip()
    if (required and not value) or len(value) > limit or "\0" in value:
        raise ShapeError("STAR 字段缺失或长度异常")
    return value


def label(value):
    return field(value.get("name") if isinstance(value, dict) else value)


def nodes(items, depth=0):
    if not isinstance(items, list) or depth > 24 or any(not isinstance(x, dict) for x in items):
        raise ShapeError("STAR 树结构异常")
    return items


def requirements(items, depth=0):
    """Deduplicate siblings only. A shared requirement retains every parent relationship."""
    result = {}
    for item in nodes(items, depth):
        number = field(item.get("businessNo"), required=True)
        kind = field(item.get("subType"), required=True).upper()
        child = item.get("children")
        entry = dict(businessNo=number, subType=kind, name=field(item.get("name"), 1024) or number,
                     process=label(item.get("process")), iterateName=field(item.get("iterateName")),
                     domainName=field(item.get("domainName")), pbiId=field(item.get("pbiId")),
                     children=requirements([] if child is None else child, depth + 1))
        key = kind, number
        if key in result and result[key] != entry:
            raise ShapeError("STAR 返回了内容不一致的重复需求")
        result[key] = entry
    return list(result.values())


def sfds_nodes(items, system, depth=0):
    for item in nodes(items, depth):
        systems = field(item.get("subSystem"), 1024)
        if item.get("matched") is not False and (not systems or system.upper() in re.split(r"[、,，;；/\s]+", systems.upper())):
            linked = item.get("isLinkedReq")
            if linked is not None and type(linked) is not bool:
                raise ShapeError("STAR 需求关联标识异常")
            yield dict(sfdsNo=field(item.get("sfdsNo"), required=True), name=field(item.get("name"), 1024),
                       nameEn=field(item.get("nameEn")), level=field(item.get("level")), subSystem=systems,
                       process=label(item.get("process")), machineVersion=field(item.get("machineVersion")),
                       healthStatus=label(item.get("healthStatus")), isLinkedReq=linked)
        if item.get("children") is not None:
            yield from sfds_nodes(item["children"], system, depth + 1)


def page_info(data, page):
    if not isinstance(data, dict) or not isinstance(data.get("pageVo"), dict) or not isinstance(data.get("sfdsTree"), list):
        raise ShapeError("未收到 SFDS 分页列表，请核对两个查询接口")
    meta = data["pageVo"]
    try:
        number, size, total = (int(str(meta[k])) for k in ("pageNo", "pageSize", "sum"))
    except (ValueError, KeyError):
        raise SyncError("STAR 分页信息缺失") from None
    if number != page or not 1 <= size <= 1000 or not 0 <= total <= 100000:
        raise SyncError("STAR 页码、分页大小或总数异常")
    return size, total


def collect(team, old, request, previous_path=None):
    """Fetch all pages before joining. Never infer SR relationships from HTML or names."""
    system = team["subSystem"]
    condition = dict(pageNo=1, pageSize=team.get("pageSize", 10), pbiId=team["pbiId"], subSystem=system)
    # The examples disagree about which path serves the list. Probe ONLY with a list
    # query, never reinterpret an array from that probe as a requirement for an SFDS.
    setting = team.get("listEndpoint", "auto")
    paths = (LIST, RELATION) if previous_path == LIST else (RELATION, LIST)
    if setting != "auto":
        paths = (setting,)
    for path in paths:
        try:
            data = request(path, {"sfdsQueryCondition": dict(condition)})
            size, total = page_info(data, 1)
            break
        except ShapeError:
            if path == paths[-1]:
                raise
    detail = RELATION if path == LIST else LIST
    catalog = {}
    pages = max(1, (total + size - 1) // size)
    seen_pages = set()
    for index in range(1, pages + 1):
        if index > 1:
            condition.update(pageNo=index, pageSize=size)
            data = request(path, {"sfdsQueryCondition": dict(condition)})
            if page_info(data, index) != (size, total):
                raise SyncError("STAR 分页在读取中发生变化，下轮重试")
        tree = data["sfdsTree"]
        if not tree and total:
            raise SyncError("STAR 列表提前结束，下轮重试")
        ids = tuple(field(item.get("sfdsNo")) for item in nodes(tree))
        if ids and ids in seen_pages and all(item.get("matched") is not False and not item.get("children") for item in tree):
            raise SyncError("STAR 重复返回同一页，下轮重试")
        seen_pages.add(ids)
        for row in sfds_nodes(tree, system):
            number = row["sfdsNo"]
            if number in catalog and row != catalog[number]:
                raise SyncError("STAR 同一特性在分页中内容不一致，下轮重试")
            catalog[number] = row

    stats = dict(pages=pages, total=total, fetched=0, skipped=0, endpoint=path)
    for number, row in catalog.items():
        previous = old.get(number)
        if (row["process"] in DONE and previous and previous["process"] in DONE
                and previous["isLinkedReq"] == row["isLinkedReq"] and previous.get("requirementsReady")):
            catalog[number] = previous
            stats["skipped"] += 1
            continue
        reqs = []
        if row["isLinkedReq"] is not False:
            reqs = requirements(request(detail, {"sfdsNo": number}))
            stats["fetched"] += 1
        # An empty response despite a positive flag can be eventual consistency.
        # Retain the last known tree and retry, even for a newly completed feature.
        complete = row["isLinkedReq"] is not True or bool(reqs)
        row["requirementsReady"] = complete
        row["requirements"] = reqs if complete else (previous or {}).get("requirements", [])
    stats["pending"] = sum(not doc["requirementsReady"] for doc in catalog.values())
    return catalog, stats
