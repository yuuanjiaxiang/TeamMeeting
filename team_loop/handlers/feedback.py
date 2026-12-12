"""Private, authenticated product feedback, independent of business modules."""
from ..common import AppError, connect, read_json


class FeedbackHandlerMixin:
    def feedback(self, method):
        user = self.current_user()
        with connect() as conn:
            if method == "GET":
                rows = conn.execute(
                    "SELECT id, title, details, created_at FROM system_feedback WHERE user_id=? ORDER BY id DESC LIMIT 100",
                    (user["id"],),
                ).fetchall()
                return {"items": [dict(row) for row in rows]}
            data = read_json(self)
            values = []
            for key, limit in (("title", 100), ("details", 3000), ("page", 500)):
                value = data.get(key, "")
                if not isinstance(value, str) or len(value.strip()) > limit:
                    raise AppError(400, f"{key}: invalid length")
                values.append(value.strip())
            if not values[0] or not values[1]:
                raise AppError(400, "Title and details are required")
            cursor = conn.execute(
                "INSERT INTO system_feedback(user_id,title,details,page) VALUES(?,?,?,?)",
                (user["id"], *values),
            )
            return {"id": cursor.lastrowid}

    def admin_feedback(self, query):
        self.require_admin()
        term = query.get("q", [""])[0].strip()
        try:
            page = int(query.get("page", ["1"])[0])
        except ValueError:
            page = 0
        if not 1 <= page <= 100000000 or len(term) > 100:
            raise AppError(400, "页码或搜索内容无效")
        source = """
            FROM system_feedback f LEFT JOIN users u ON u.id=f.user_id
            WHERE instr(lower(f.title || char(10) || f.details || char(10) ||
                        coalesce(u.display_name,'') || char(10) || coalesce(u.username,'')),
                        lower(?)) > 0
        """
        with connect() as conn:
            total = conn.execute("SELECT count(*) " + source, (term,)).fetchone()[0]
            rows = conn.execute("""
                SELECT f.id, f.title, f.details, f.page, f.created_at, u.display_name, u.username
            """ + source + " ORDER BY f.id DESC LIMIT 20 OFFSET ?", (term, (page-1)*20))
            return {"total": total, "items": [dict(row) for row in rows]}
