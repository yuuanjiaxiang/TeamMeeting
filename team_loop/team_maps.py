"""Four maps content definitions and scoring from persisted, team-scoped data."""
import datetime as dt
import json
import re

from .common import AppError

MAPS = {
    "business": ("业务地图", "树干", "找差距 · 定战略 · 定目标"),
    "organization": ("组织地图", "枝干", "理关系 · 抓关键 · 建机制"),
    "talent": ("人才地图", "树叶", "明需求 · 做盘点 · 育人才"),
    "climate": ("氛围地图", "气候", "赋灵魂 · 闻味道 · 造氛围"),
}
RATINGS = {"green": "绿", "yellow": "黄", "red": "红"}
CLIMATE = ("目标共识", "责任担当", "跨组协作", "开放反馈", "质量意识", "复盘学习", "认可激励", "团队关怀")
MATRIX = {
    "管理": ("目标管理", "任务分解", "计划推进", "风险管理", "跨组协作", "人才培养"),
    "设计": ("需求分析", "架构设计", "接口设计"),
    "开发": ("编码实现", "调试定位", "单元测试", "集成验证", "交付维护"),
}
RADAR = ("业务理解", "技术深度", "问题解决", "交付质量", "协作沟通", "成长潜力")
RISKS = {"low": "低", "medium": "中", "high": "高"}
STATES = {"todo": "未开始", "doing": "进行中", "done": "已完成", "risk": "风险"}
PRIORITIES = {"high": "高", "normal": "中", "low": "低"}
QUESTIONS = (
    "我们为谁交付什么？", "当前最大的差距是什么？", "本季度只打哪几场仗，明确放弃什么？",
    "资源线和项目线如何分工？", "哪个接口最容易卡住交付？", "哪三项能力和哪些机制最急需建设？",
    "哪些关键岗位没有后备？", "哪些人岗或能力差距会影响目标？", "本季度培养谁，怎么验收？",
    "提倡和制止哪些具体行为？", "哪些现象说明氛围需要改进？", "PL 自己最需要改变什么？",
)
ACTIONS = (
    ("A1", "business", "明确定位"), ("A2", "business", "找出差距与取舍"), ("A3", "business", "定下目标和挑战"),
    ("B1", "organization", "理顺阵型与接口"), ("B2", "organization", "锁定关键能力"), ("B3", "organization", "建运行机制"),
    ("C1", "talent", "盘点人员与关键风险"), ("C2", "talent", "确定培养及后备计划"),
    ("D1", "climate", "明确信条和氛围问题"), ("D2", "climate", "执行并复盘改进"),
)


def field(key, label, kind="text"):
    return {"key": key, "label": label, "kind": kind}


def block(key, label, help_text, *fields, rows=0, fixed=False):
    return {"key": key, "label": label, "help": help_text, "fields": fields, "rows": rows, "fixed": fixed}


F = field
B = block
BLOCKS = {
    "business": (
        B("vision", "团队愿景", "用一句话写清团队想成为怎样的团队。", F("statement", "愿景")),
        B("mission", "使命与定位", "写明交付对象及四项组织职责。", F("audience", "交付对象"),
          *(F("d"+str(i), f"职责 {i}") for i in range(1, 5))),
        B("scope", "业务范围", "说明承担的业务和明确的边界。", F("work", "做什么", "long"), F("boundary", "不做什么", "long")),
        B("gaps", "差距分析", "最多 5 条，对照目标与当前状态。", F("topic", "差距"), F("target", "目标"), F("actual", "现状"), rows=5),
        B("strategy", "战略与取舍", "聚焦本周期优先事项，写清放弃或推迟的工作。", F("focus", "优先做什么", "long"), F("tradeoff", "不做什么", "long")),
        B("goals", "TOP3 目标", "每个目标有指标和目标值。", F("name", "目标"), F("metric", "指标"), F("target", "目标值"), rows=3, fixed=True),
        B("challenges", "TOP3 挑战", "写清阻碍交付的业务挑战。", F("name", "挑战"), F("impact", "对交付的影响"), rows=3, fixed=True),
    ),
    "organization": (
        B("lines", "资源线与项目线", "说明两条线的责任边界。", F("resource", "资源线", "long"), F("project", "项目线", "long")),
        B("structure", "结构与运作", "写明组织阵型和日常运作方式。", F("shape", "阵型", "long"), F("operation", "运作方式", "long")),
        B("interfaces", "周边接口", "至少 2 个，明确对接方和交付物。", F("party", "对接方"), F("delivery", "交付物"), rows=20),
        B("capabilities", "TOP3 关键能力", "3 条关键能力，每条选择一项承接的挑战。", F("name", "关键能力"), F("challenge", "承接挑战", "challenge"), rows=3, fixed=True),
        B("meetings", "会议机制", "至少 3 项，每项说明节奏、议题和责任人。", F("rhythm", "节奏"), F("topic", "议题"), F("owner", "责任人", "member"), rows=20),
        B("ledger", "能力台账", "用建设进度和责任人跟踪能力建设。", F("capability", "关键能力", "capability"), F("progress", "建设进度"), F("owner", "责任人", "member"), rows=20),
    ),
    "talent": (
        B("roles", "岗位职责", "每个岗位写清职责、主责和后备。", F("role", "岗位"), F("duty", "职责"), F("owner", "主责", "member"), F("backup", "后备", "member"), rows=50),
        B("people", "人员透视", "汇总当前团队直属成员及关键人风险。"),
        B("matrix", "能力矩阵", "汇总员工档案中的 14 项评级。"),
        B("radar", "能力雷达", "汇总员工档案中的六维能力评分。"),
        B("matches", "匹配审视", "至少 2 条，写明人岗差距与应对。", F("member", "成员", "member"), F("gap", "岗位或能力差距"), F("response", "应对"), rows=50),
        B("stability", "稳定性", "记录关键岗位风险及稳定措施。", F("assessment", "判断与措施", "long")),
        B("plans", "发展计划", "至少 2 条，明确培养谁、补哪项能力和如何验收。", F("member", "成员", "member"),
          F("capability", "关键能力", "capability"), F("plan", "培养计划"), F("acceptance", "验收方式"), rows=50),
    ),
    "climate": (
        B("belief", "关键词与信条", "至少 3 个关键词，写一句可引用的信条。", F("keywords", "关键词（用逗号或换行分隔）", "long"), F("creed", "信条")),
        B("checks", "8 维审查", "至少 6 维评级。红项进入概览，建议补充事实。", F("rating", "评级", "rating"), F("evidence", "观察与事实"), rows=8, fixed=True),
        B("incentives", "激励规则", "写清达成什么、提倡什么、激励什么。", F("result", "达成"), F("encourage", "提倡"), F("reward", "激励")),
        B("quality", "质量文化", "写明复盘、技术债及案例固化方式。", F("review", "复盘"), F("debt", "技术债"), F("cases", "案例固化")),
        B("management", "管理风格", "对应 Q12，写清 PL 自己要改变的行为。", F("change", "自我改进项", "long")),
    ),
}
del F, B


def schema():
    return dict(maps=MAPS, blocks=BLOCKS, questions=QUESTIONS, actions=ACTIONS, climate=CLIMATE,
                matrix=MATRIX, radar=RADAR, ratings=RATINGS, risks=RISKS, statuses=STATES, priorities=PRIORITIES)


def clean_text(value, limit=240):
    if not isinstance(value, str) or len(value) > limit:
        raise AppError(400, f"请填写有效内容，最多 {limit} 字")
    return value.strip()


def object_value(value):
    if not isinstance(value, dict):
        raise AppError(400, "数据格式不正确")
    return value


def option(value, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise AppError(400, "选项不正确")
    return value


def member_value(value, allowed, required=False):
    if value in ("", None) and not required:
        return None
    if type(value) is not int or value not in allowed:
        raise AppError(400, "请选择当前团队的在册成员")
    return value


def clean_map(section, data, roster, previous):
    def row(fields, submitted, old):
        submitted = object_value(submitted)
        result = {}
        for spec in fields:
            key, kind = spec["key"], spec["kind"]
            value = submitted.get(key, "")
            if kind == "member":
                allowed = roster | {old.get(key)} if type(old.get(key)) is int else roster
                result[key] = member_value(value, allowed)
            elif kind == "rating":
                result[key] = option(value, {"", *RATINGS})
            elif kind in ("challenge", "capability"):
                prefix = "T" if kind == "challenge" else "K"
                result[key] = option(value, {"", *(f"{prefix}{i}" for i in range(1, 4))})
            else:
                result[key] = clean_text(value, 2500 if kind == "long" else 240)
        return result

    result = {}
    for b in BLOCKS[section]:
        key, fields, maximum = b["key"], b["fields"], b["rows"]
        if not fields:
            continue
        if maximum:
            values = data.get(key, [])
            if not isinstance(values, list) or len(values) > maximum:
                raise AppError(400, f"{b['label']}最多 {maximum} 条")
            old = previous.get(key, [])
            if b["fixed"]:
                values = values + [{} for _ in range(maximum - len(values))]
            items = [row(fields, value, old[i] if i < len(old) else {}) for i, value in enumerate(values)]
            result[key] = items if b["fixed"] else [item for item in items if any(item.values())]
        else:
            result[key] = row(fields, data.get(key, {}), previous.get(key, {}))
    return result


def clean_profile(data):
    ratings = object_value(data.get("matrix", {}))
    radar = object_value(data.get("radar", {}))
    result = {key: clean_text(data.get(key, ""), 1200) for key in
              ("years", "grade", "strengths", "weaknesses", "development")}
    result["risk"] = option(data.get("risk", ""), {"", *RISKS})
    result["matrix"] = {key: option(ratings.get(key, ""), {"", *RATINGS}) for group in MATRIX.values() for key in group}
    result["radar"] = {}
    for key in RADAR:
        value = radar.get(key)
        if value is not None and (type(value) is not int or not 1 <= value <= 5):
            raise AppError(400, "雷达评分须为 1–5")
        result["radar"][key] = value
    return result


def valid_answer(value):
    meaningful = "".join(c for c in value if c.isalnum())
    meaningful = re.sub("差不多|还行|正常", "", meaningful)
    return len(meaningful) >= 10


def quarter_today():
    now = dt.date.today()
    return f"{now.year} Q{(now.month - 1) // 3 + 1}"


def filled(row, *fields):
    return all(row.get(field) for field in fields)


def count_rows(rows, *fields):
    return sum(filled(row, *fields) for row in rows)


def percent(n, d):
    return round(100 * n / d) if d else 0


def calculate(documents, members, initiatives, reviews):
    blank = {}
    biz = documents.get("business", blank)
    org = documents.get("organization", blank)
    talent = documents.get("talent", blank)
    climate = documents.get("climate", blank)
    roster = {p["id"] for p in members}
    goals = biz.get("goals", [])
    challenges = biz.get("challenges", [])
    abilities = org.get("capabilities", [])
    challenge_ids = {f"T{i}" for i, row in enumerate(challenges, 1) if row.get("name")}
    ability_ids = {f"K{i}" for i, row in enumerate(abilities, 1) if row.get("name")}
    plans = talent.get("plans", [])
    ratings = climate.get("checks", [])
    rated = sum(row.get("rating") in RATINGS for row in ratings)
    matrix_cells = sum(sum(value in RATINGS for value in p["profile"].get("matrix", {}).values()) for p in members)
    radar_count = sum(sum(value is not None for value in p["profile"].get("radar", {}).values()) for p in members)
    risk_count = sum(p["profile"].get("risk") == "high" for p in members)
    goal_count = count_rows(goals, "name", "metric", "target")
    challenge_count = len(challenge_ids)
    qualified_plans = [row for row in plans if row.get("member") in roster and row.get("capability") in ability_ids and filled(row, "plan", "acceptance")]
    questions = documents.get("diagnosis", {}).get("answers", {})
    answered = {i for i in range(1, 13) if valid_answer(questions.get(str(i), ""))}
    simple = documents.get("checklist", {})
    simple_done = sum(row.get("status") == "done" and bool(row.get("note")) for row in simple.values())
    active = [action for action in initiatives if action.get("id")]
    qualified = [action for action in active if action.get("member_id") in roster and filled(action, "content", "due_date", "acceptance")]
    qualified_ids = {action["id"] for action in qualified}
    action_count = sum(action["member_id"] in roster and bool(action["due_date"]) for action in active)
    done = sum(action["status"] == "done" for action in active)
    risk = sum(action["status"] == "risk" for action in active)
    climate_red = sum(row.get("rating") == "red" for row in ratings)
    belief = climate.get("belief", blank)
    words = {word.strip() for word in re.split(r"[,，、\n]+", belief.get("keywords", "")) if word.strip()}
    checks = {
        "business": {
            "vision": filled(biz.get("vision", blank), "statement"),
            "mission": filled(biz.get("mission", blank), "audience", "d1", "d2", "d3", "d4"),
            "scope": filled(biz.get("scope", blank), "work", "boundary"),
            "gaps": bool(biz.get("gaps")) and all(filled(row, "topic", "target", "actual") for row in biz["gaps"]),
            "strategy": filled(biz.get("strategy", blank), "focus", "tradeoff"),
            "goals": goal_count == 3,
            "challenges": challenge_count == 3,
        },
        "organization": {
            "lines": filled(org.get("lines", blank), "resource", "project"),
            "structure": filled(org.get("structure", blank), "shape", "operation"),
            "interfaces": count_rows(org.get("interfaces", []), "party", "delivery") >= 2,
            "capabilities": len(ability_ids) == 3 and all(row.get("challenge") in challenge_ids for row in abilities),
            "meetings": sum(filled(row, "rhythm", "topic") and row.get("owner") in roster for row in org.get("meetings", [])) >= 3,
            "ledger": bool(org.get("ledger")) and all(row.get("owner") in roster and row.get("capability") in ability_ids and row.get("progress") for row in org["ledger"]),
        },
        "talent": {
            "roles": bool(talent.get("roles")) and all(filled(row, "role", "duty") and row.get("owner") in roster
                      and row.get("backup") in roster and row["owner"] != row["backup"] for row in talent["roles"]),
            "people": bool(members) and all(p["profile"].get("risk") in RISKS for p in members),
            "matrix": bool(members) and all(any(p["profile"].get("matrix", {}).values()) for p in members),
            "radar": bool(members) and all(any(p["profile"].get("radar", {}).values()) for p in members),
            "matches": sum(row.get("member") in roster and filled(row, "gap", "response") for row in talent.get("matches", [])) >= 2,
            "stability": filled(talent.get("stability", blank), "assessment"),
            "plans": len(qualified_plans) >= 2,
        },
        "climate": {
            "belief": len(words) >= 3 and bool(belief.get("creed")),
            "checks": rated >= 6,
            "incentives": filled(climate.get("incentives", blank), "result", "encourage", "reward"),
            "quality": filled(climate.get("quality", blank), "review", "debt", "cases"),
            "management": filled(climate.get("management", blank), "change"),
        },
    }
    merged = {"business": {"scope": ("strategy",)}, "organization": {"lines": ("structure",)},
              "talent": {"matrix": ("radar",), "matches": ("stability",)}, "climate": {"quality": ("management",)}}
    checklist = []
    for section, flags in checks.items():
        groups = merged[section]
        combined = {key for group in groups.values() for key in group}
        labels = {b["key"]: b["label"] for b in BLOCKS[section]}
        for key, passed in flags.items():
            if key not in combined:
                keys = (key, *groups.get(key, ()))
                checklist.append(dict(map=section, name="与".join(labels[k] for k in keys),
                                      passed=all(flags[k] for k in keys)))
    linked_challenges = {row.get("challenge") for row in abilities if row.get("name")} & challenge_ids
    planned = {row["capability"] for row in qualified_plans}
    actionable = {action["link_key"] for action in qualified}
    priority_gaps = challenge_ids | {f"C{i}" for i, row in enumerate(ratings, 1) if row.get("rating") == "red"}
    # Member-linked work uses stable member IDs, independent of roster order.
    team_work = ability_ids | {f"M{p['id']}" for p in members if p["profile"].get("risk") == "high"}
    this_quarter = [review for review in reviews if review["period"] == quarter_today()]
    dims = {
        "completeness": sum(item["passed"] for item in checklist),
        "logic": round(5 * len(linked_challenges) / 3 + 5 * len(planned) / 3
                       + 5 * len(priority_gaps & actionable) / (len(priority_gaps) or 1)
                       + 5 * len(team_work & actionable) / (len(team_work) or 1)
                       + 3 * len(answered) / 12 + int(1 in answered) + int(3 in answered)),
        "quantification": round(8 * goal_count / 3 + 6 * matrix_cells / (14 * len(members) or 1) + 6 * rated / 8),
        "action": round(10 * action_count / (len(active) or 1)
                        + 4 * sum(action["status"] == "done" for action in qualified) / (len(qualified) or 1)
                        + 6 * simple_done / 10),
        "iteration": 10 * bool(this_quarter) + 5 * any(r["start_action_id"] in qualified_ids for r in this_quarter),
    }
    score = sum(dims.values())
    return {
        "score": score, "level": "优秀" if score >= 85 else "合格" if score >= 70 else "需返工" if score >= 50 else "建议重做共创",
        "dimensions": dims, "checklist": checklist, "map_checks": checks,
        "progress": {key: percent(sum(values.values()), len(values)) for key, values in checks.items()},
        "counts": dict(goals=goal_count, challenges=challenge_count, members=len(members), climate_red=climate_red,
                       high_risk=risk_count, actions=len(active), done=done, risk=risk,
                       action_rate=percent(done, len(active)), matrix=matrix_cells, radar=radar_count, rated=rated,
                       answered=len(answered), simple_done=simple_done),
        "answered": sorted(answered), "quarter": quarter_today(),
    }


def decode(value):
    return json.loads(value) if value else {}


def encode(value):
    return json.dumps(value, ensure_ascii=False)
