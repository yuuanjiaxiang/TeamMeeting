"""Read models shared by the atlas tabs. Source modules are read-only here."""
import datetime as dt
import re

from .atlas_access import MAPS
from .atlas_records import AXES, KINDS, marks, members, num, records, visible_record
from .common import AppError


def outline(a):
    rights = {key: {mode:a.ids(key, (mode,)) for mode in ("read", "edit", "self")} for key in MAPS}
    ids = {n for rights_map in rights.values() for group in rights_map.values() for n in group}
    return {"root": a.root, "selected": a.selected, "actor": a.user["id"], "maps": rights, "axes": AXES,
            "orgs": [public_org(u) for n,u in a.units.items() if n in ids]}


def public_org(u):
    return {k:u[k] for k in ("id","name","path","parent_id")}


def upper_references(conn, a, key, entries):
    """Only link labels cross the team boundary, never parent records or rosters."""
    refs = []
    editable = bool(a.ids(key, ("edit",)))
    linked = {r[field] for r in entries for field in ("goal_id", "role_id", "parent_role_id") if r[field]}
    if not editable and not linked:
        return refs
    for kind in (("goal", "role") if key == "business" else ("role",)):
        orgs = a.reference_orgs(KINDS[kind])
        if not orgs:
            continue
        rows = conn.execute(f"""SELECT id, org_id, json_extract(payload, '$.title') AS title
            FROM atlas_entries WHERE kind=? AND org_id IN ({marks(orgs)}) ORDER BY org_id,day DESC,id DESC""",
            [kind, *orgs])
        refs.extend(dict(id=r["id"], kind=kind, team=a.units[r["org_id"]]["name"], title=r["title"])
                    for r in rows if editable or r["id"] in linked)
    return refs


def month_offset(day, offset):
    n = (day.year - 1) * 12 + day.month - 1 + offset
    return dt.date(n // 12 + 1, n % 12 + 1, 1)


def climate(conn, a, orgs, month):
    if not re.fullmatch(r"(19|20)\d{2}-(0[1-9]|1[0-2])", month):
        raise AppError(400, "月份无效")
    first = dt.date.fromisoformat(month+"-01")
    months = [month_offset(first, i).strftime("%Y-%m") for i in range(-5, 1)]
    bounds = [months[0]+"-01", month_offset(first,1).isoformat()]
    events = []
    counts = {m:dict(activity=0,thanks=0,moments=0) for m in months}
    def visible(module):
        return bool(a.user["role"] == "admin" or conn.execute("""SELECT 1 FROM module_permissions
                    WHERE user_type_key=? AND module_key=? AND can_view=1""", (a.user["user_type"],module)).fetchone())
    def collect(key, sql, params):
        for r in conn.execute(sql, params):
            bucket = r["day"][:7]
            if bucket in counts:
                counts[bucket][key] += 1
                if bucket == month:
                    events.append({**dict(r), "source":key})
    slot = marks(orgs)
    collect("activity",f"""SELECT id,day,json_extract(payload,'$.title') AS title,org_id
        FROM atlas_entries WHERE kind='activity' AND org_id IN ({slot}) AND day>=? AND day<?""",[*orgs,*bounds])
    sources = {"activity":True, "moments":visible("moments"), "thanks":visible("thanks")}
    if sources["moments"]:
        collect("moments",f"""SELECT id,event_date AS day,title,org_unit_id AS org_id FROM team_moments
            WHERE deleted_at IS NULL AND org_unit_id IN ({slot}) AND event_date>=? AND event_date<?""", [*orgs,*bounds])
    if sources["thanks"]:
        totals = conn.execute(f"""SELECT substr(v.created_at,1,7) AS bucket,COUNT(*) AS total
            FROM thank_you_votes v JOIN users g ON g.id=v.voter_id JOIN users r ON r.id=v.receiver_id
            WHERE (g.org_unit_id IN ({slot}) OR r.org_unit_id IN ({slot})) AND v.created_at>=? AND v.created_at<?
            GROUP BY bucket""", [*orgs,*orgs,*bounds])
        for bucket, total in totals:
            if bucket in counts:
                counts[bucket]["thanks"] = total
    events.sort(key=lambda e:(e["day"],e["id"]),reverse=True)
    return dict(month=month, months=counts, sources=sources, events=events)


def view(conn, a, key, params):
    orgs = a.ids(key)
    own_org = a.user["org_unit_id"]
    can_self = key == "talent" and bool(a.mode(key, own_org))
    if not orgs and not can_self:
        raise AppError(403, "未获得该地图授权")
    people = members(conn, orgs)
    personal = next((m for m in members(conn, [own_org]) if m["user_id"] == a.user["id"]), None) if can_self else None
    if personal and all(m["id"] != personal["id"] for m in people):
        people.append(personal)
    result = dict(people=people, entries=[])
    if key == "talent":
        mid = params.get("member")
        mid = num(mid) if mid else (personal or (people[0] if people else {})).get("id")
        chosen = next((m for m in people if m["id"] == mid),None)
        if mid and not chosen:
            raise AppError(403, "成员不在授权范围内")
        result.update(member=mid, own_member=(personal or {}).get("id"), roles=[])
        if chosen:
            cid = chosen["org_id"]
            result["entries"] = [r for r in records(conn,["assessment","follow","milestone"],[cid],mid)
                                 if visible_record(r,a.user["id"])]
            result["roles"] = [r for r in records(conn,["role"],a.ids("organization"))
                               if r["org_id"]==cid or r["member_id"]==mid or r["backup"]==mid]
    elif key == "climate":
        month = params.get("month") or dt.date.today().strftime("%Y-%m")
        result.update(climate(conn,a,orgs,month))
        result["entries"] = [r for r in records(conn, ["activity","reflection"],orgs) if r["day"].startswith(month)]
    else:
        result["entries"] = records(conn, [k for k in KINDS if KINDS[k]==key],orgs)
        # Never expand through a relationship past the grants of the other map.
        result["related"] = records(conn, ["role"] if key=="business" else ["project"],
            sorted(set(orgs) & set(a.ids("organization" if key=="business" else "business"))))
        if key == "business":
            latest = {}
            for r in records(conn,["assessment"],sorted(set(orgs) & set(a.ids("talent")))):
                latest.setdefault(r["member_id"], {"member_id":r["member_id"], "levels":r["levels"], "day":r["day"]})
            result["abilities"] = list(latest.values())
    if key != "climate":
        result["references"] = upper_references(conn, a, key, result["entries"])
    return result
