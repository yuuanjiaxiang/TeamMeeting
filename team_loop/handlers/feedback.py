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
