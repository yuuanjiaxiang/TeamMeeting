# System feedback and interaction fixes

The right-edge question button expands on hover or keyboard focus. Click to
submit a title and description, or read the latest 100 personal submissions.
Login is required. Personal history is author-only. Administrators can open 系统配置中心 → 反馈管理 to search all submissions across teams, newest first. This view is read-only.

Implementation is isolated in `static/feedback.js`,
`team_loop/handlers/feedback.py`, and the `system_feedback` table. Normal database
backups include feedback. The endpoint stores the page pathname only, excluding
query strings that might contain sensitive values. Do not include passwords or
tokens in feedback descriptions.

Interaction fixes live in `static/interaction-fixes.css`: viewport-constrained
full-photo previews, scrollable process graphs, and top-layer toast messages.
Moment uploads reject originals over 12 MB and show a persistent form error.

Validation: handler import, frontend JavaScript syntax, and
`scripts/feedback_smoke_test.py` passed. The isolated HTTP test covers repeated
schema initialization, authenticated submission, author-only reads, unauthenticated
denial, and invalid input. Browser layout still requires visual verification.
