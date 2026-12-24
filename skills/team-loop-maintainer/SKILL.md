---
name: team-loop-maintainer
description: Maintain, extend, debug, test, document, and deploy the Team Loop Rust/Python/SQLite/vanilla-JavaScript application. Use for Team Loop feature work, UI fixes, permission changes, API or schema changes, backup/recovery work, Windows deployment, gray releases, production promotion, and repository documentation.
---

# Team Loop Maintainer

Work from the repository root. Preserve the Rust HTTP service and Python compatibility modules, vanilla frontend, SQLite data model, Linux background deployment flow and Windows compatibility, and existing Chinese product language unless the user explicitly approves an architectural change.

## Branch boundary

Main includes the desktop whiteboard UI, four maps and release management. Use the transfer timeline and detail drawer as the single release workspace. Follow `docs/RELEASES.md`: validate Excel and JSON through the same importer, scope edits by team, stable ID and serial, preserve links when editing shared tickets, and never propagate verification across delivery targets. Keep actual fork time on the feature, merges on individual routes and transfer dates on the schedule. Never infer missing fork dates. Explicit form clears differ from blank Excel cells. Require actual merge and package dates before confirming inclusion.

Read `docs/BRANCHES.md` before branch changes or deployment. `main` excludes the AI dashboard and DSH collector; maintain those only on `codex/ai-audit-dashboard`. Do not re-register their routes, UI, permissions or migrations on main without explicit approval. Preserve existing database tables and client queues during code rollback; use separate checkouts and isolated databases for parallel previews. This boundary does not remove the existing knowledge-base guidance or enterprise SSO.

## Start every task

For STAR integration, read `docs/SFDS.md`. Keep the timer opt-in and unique per service. The Rust listener uses the local Python worker for catalog-aware matching. Match within one team, honor explicit revision choices (including detach), scope SRs by route and never rewrite confirmed package membership. Run `scripts/sfds_smoke_test.py`, `scripts/sfds_binding_smoke_test.py`, `node scripts/release_sfds_test.mjs` and the Rust `sfds_binding` contract against disposable data. Never commit intranet credentials or real snapshots.

For release graph work, keep the Rust and Python `calendar?graph=1` queries aligned. Draw one lane per source feature even when it has no transfer plan or target. Route each merge to its own target ID; never treat a transfer, a merge and package confirmation as the same event. Check B/V11 (three lanes, B-F01 has three targets), target-only filters, and unscheduled creation with `node scripts/release_timeline_test.mjs` and `python scripts/releases_smoke_test.py`.

Keep the date ruler pinned above the release graph and the trunk/feature rail pinned on the left. Render dates only in graph labels, tooltips and read-only schedules; preserve timestamps for editing and same-day ordering. Test scrolling on both axes and hover/focus a multi-target feature to verify its source and all visible returns highlight together.

The compact release graph pins merge targets to the right. Keep one row per feature, sized to fit every target. Outside the member's normal `accessible` scope, `read_teams` combines the guest template with explicit member/release read grants gated by account type. Never extend write or coordination scope. Exercise both backends with the disposable `member_switch` smoke suite.

1. Read `README.md` and the relevant file under `docs/`.
2. Read `references/project-map.md` for module ownership and high-risk boundaries.
3. Run `git status -sb`; preserve unrelated worktree changes.
4. Locate code with `rg` before editing.
5. Inspect both the frontend and backend path for any permissioned feature.

Use these references conditionally:

- Read `../../docs/USER_GUIDE.md` for user-visible behavior and terminology.
- Read `../../docs/DEVELOPMENT.md` before adding modules, routes, tables, permissions, forms, or dialogs.
- Read `../../docs/API.md` for endpoint conventions.
- Read `../../docs/DATABASE.md` for schema, migration, backup, or restore work.
- Read `../../docs/DEPLOYMENT.md` for service, gray, production, or rollback work.
- Read `../../docs/PROJECT_FOLLOWUP.md` for follow-up metrics, reports, draft preservation, or merging business improvements into a deployment with customized SSO.
- Read `references/release-checklist.md` before any commit, push, gray deployment, promotion, or rollback.

## Implement changes

### Product and UI

- Feedback is a global authenticated utility, not an organization business module. Keep its routes and UI isolated in `src/api.rs`, the compatibility handler and `static/feedback.js`; reads must remain author-only unless a separately permissioned triage interface is implemented. Read `docs/FEEDBACK.md` and run `scripts/feedback_smoke_test.py` when changing it. Preserve viewport-fit gallery previews and top-layer error messages from `static/interaction-fixes.css`.

- Target desktop only. Verify eight member columns at 2560x1440 and six at 1920x1080, with equal heights and aligned actions at 100% zoom. Reflow down to a 1024px window (1000px layout minimum plus scrollbar) without global zoom or clipping.

- Keep operational pages compact, scannable, and task-focused.
- For the process start dialog, keep the compact tree as the only scrolling preview. Scope badge styles to the actual badge, not all descendant spans. At 1280x720 check all nine sample steps, branch labels and the start action; verify larger trees scroll locally.
- Follow the [project UI principles](../../README.md#项目基本原则) when designing or reviewing interactions. Use Tooltip for optional explanations, Toast for brief results, Alert for persistent notices or errors, Modal for a required decision, and Popconfirm for a lightweight confirmation beside its trigger.
- Use a dialog for a short, self-contained task, a drawer when users need to compare with the original view, and a dedicated page for a complex independent workflow. Check that essential information stays visible, feedback is not duplicated, and confirmations explain the consequences and offer cancellation.
- Use event delegation for dynamically rendered controls.
- Escape every user-controlled value before injecting HTML.
- Preserve independent scrolling for long lists and stable calendar/table dimensions.
- Keep dashboard metric details in `static/dashboard-details.js` and `dashboard-details.css`; read `docs/DASHBOARD_SCOPE.md` before changing rollups. Reuse metric query filters, enforce self/admin target access and independent black-score visibility, and invalidate snapshots on auth/member/organization/period changes. Run `scripts/dashboard_details_test.mjs` and `scripts/organization_scope_smoke_test.py`.
- Keep the sidebar organization switcher hierarchical and collapsible; expand only the selected path by default, keep deep trees internally scrollable, and verify wide and narrow desktop layouts.
- Use only the whiteboard style (static `data-theme="miro"`). Keep body text at 14px, page headings at 26px and panel headings at 18px. Do not add theme switching or phone-only controls.
- Make each page reload its latest data when opened.
- Calendar batch selection belongs to `static/meeting-calendar-planner.js`; clear it on identity/organization changes and retain dates across month changes. Keep batch agenda writes in `src/meetings.rs` and the compatibility handler, atomic and exact-team scoped, and run `scripts/meeting_batch_smoke_test.py`. Desktop adaptations belong to `static/responsive-desktop.css`; use CSS viewport widths rather than screen resolution or global zoom, and keep category colors stable with readable text labels.

### Permissions

- For four maps, follow `docs/TEAM_MAPS.md`. Never substitute admin roles or user-type flags for the per-account allowlist. Search by name/account; new grants cover all four maps, while legacy per-map grants can still be revoked. Subtree grants permit switching teams, not aggregation: keep all four maps local even for legacy `scope=tree` calls. Limit ancestor links to authorized goal and role labels. Verify private notes, immediate revocation, and aggregate-only Thank You with `python scripts/team_maps_smoke_test.py`; run `node scripts/atlas_views_test.mjs` for the UI. Do not import legacy scores into employee histories.
- Treat frontend visibility as presentation only.
- Enforce admin, ownership, module, and action permissions in the relevant `team_loop/handlers/` domain module.
- Register new modules in `MODULE_CATALOG`, initial permissions, `module_for_path()`, frontend `pages`, and loaders.
- Treat user types as administrator-defined data. Never branch business behavior on a display name or assume fixed internal/partner type keys.
- Keep module permissions separate from business participation scopes (`members`, `morning`, `rules`, `thanks`); enforce both in backend queries and writes.
- Keep organization visibility separate from user-type permissions. Resolve `/org/...` through `organization_context()`, treat `X-Team-Org-Path` as an untrusted selection, and scope every people-centered read and write on the server.
- Separate direct members, inherited ancestors, and broader route visibility. Meetings and announcement topics inherit downward; morning items, shifts, attendance, and red/black scores use direct members. Thank You is the narrow exception: recipients may be selected from the current accessible descendant tree, sender activity remains visible at the source level, and incoming ancestor recognition is visible and counted at the receiver's direct level.
- Treat meeting topic libraries, machines, and Team Moments as exact-team assets. Scope them with `organization_current_entity_filter()` and never inherit them across organization levels.
- Use descendant users only for explicit coordination actions such as assigning an owner to an upper-level meeting agenda, an administrator inspecting a member workbench, or selecting a downward Thank You recipient. Do not reuse that scope for attendance, shifts, morning meetings, or scores.
- Test admin view, admin user view, at least two custom user types, and the dynamic guest template when the change affects access.

### Backend and data

- Read `docs/PERFORMANCE.md` for page loading and performance contracts. Register page loaders in `static/page-registry.js`; keep new business UI/handlers in domain-owned files. Do not restore all-module refreshes or per-day month requests. Run `scripts/performance_ui_test.mjs` and `scripts/performance_smoke_test.py` after scheduling, pagination, static caching, or concurrency changes. Preserve uncached permissioned business reads and never automatically retry writes.

- Use parameterized SQL and one transaction for multi-step writes.
- Record significant writes with `ctx.audit().log(...)` or `write_audit()`.
- Prefer soft deletion and recycle-bin integration for business history.
- Add schema changes through idempotent `CREATE TABLE IF NOT EXISTS`, `ensure_column()`, and conditional updates in `init_db()`.
- See `docs/RUST.md` for the current migration boundary. Register Rust handlers in `src/api.rs` and keep business code in domain modules. Preserve `server.py` for older schema upgrades and Python deployments.
- Regenerate the Rust baseline and column manifest with `python scripts/export_rust_schema.py` after schema changes. Test new and upgraded databases using the real Rust listener.
- Preserve WAL, per-request connections, busy timeout, bounded HTTP workers, and the one-minute session-touch throttle when changing concurrency-sensitive code.
- Preserve the bounded per-origin SSO HTTP pool, same-origin redirect protection, and Discovery cache stampede guard. Run both SSO smoke tests after changing identity-provider networking.
- Keep completed morning items visible for exactly the next Monday-Friday workday as read-only review rows; do not create another persisted carryover row for completed work.
- Poll only the lightweight morning version endpoint. Auto-refresh the full list only when no editor is active; otherwise show a pending-update state. Validate morning ordering against the complete direct-member participant set and keep drag plus arrow controls.
- Keep follow-up reads in `handlers/followup.py`: merge carryover chains at the cutoff date, distinguish real edits from automatic inheritance, and exclude completed work from pending-risk counts. Preserve list drafts and their original optimistic version across filtering or refresh; never force-save a stale draft.
- Never commit or manually overwrite files under `data/`.
- Never test destructive migrations against the production database.
- Generate large preview data with `scripts/seed_scale_mock.py` after Gray deployment. Keep its gray-only path guard, SQLite backup, `[MOCK]` ownership markers, repeatable cleanup, single transaction, and post-write integrity checks intact.
- For releases and four maps on a disposable 100-person demo only, follow `docs/DEVELOPMENT.md` section 11. Run `scripts/seed_scale_modules.py --database <gray.db>` in memory before using `--apply`. Preserve existing main nodes and grants; never clear records to bypass the duplicate guard. Verify B-F01 across B, C and 2B and all four maps in the selected team.

### Cross-module behavior

- Keep users and member profiles consistent.
- Validate member ordering against the complete member set visible in the selected organization route, return that same scoped list, and retain arrow controls as the keyboard/touch fallback for drag sorting.
- Treat OAuth2/OIDC settings as secrets: keep manual authorization, access-token and UserInfo endpoints grouped for administrators but never expose them publicly; isolate Client ID/Secret fields from browser credential autofill, never expose Client Secret, preserve password fields when submitted blank, and never persist or audit diagnostic Access Tokens. Resolve configured claim paths case-insensitively, support common OneAccess `userName`/`name`/`id` claims and common response envelopes, use `get_user_info` for the OneAccess OAuth2 preset, use employee ID as the managed account link, preserve the provider plus `sub` (or provider user ID) as the stable identity, map the deepest configured SSO group only into `suggested_org_unit_id`, and auto-provision unknown identities only as root-organization `guest` accounts with `classification_pending=1` until an administrator assigns a type and team. Bind the current `/org/...` route and allowlisted `view` to the one-time SSO state, reject external return targets, and restore only pages the authenticated user may access. Never move an existing account or historical data during login.
- Migrate organization-owned history only through `scripts/migrate_org_data.py`: preview first, back up before apply, keep the row manifest, and validate rollback on gray data before production.
- Keep public-domain traffic behind a loopback Nginx upstream. Trust forwarded IP/protocol only when `TEAM_LOOP_TRUST_PROXY=1` and the direct peer is loopback; HTTP login, SSO endpoints/callbacks and mutations are allowed by default in production per the deployment requirement. Preserve opt-in `TEAM_LOOP_REQUIRE_HTTPS=1` enforcement and issue Secure cookies for HTTPS proxy requests.
- Keep workbench and morning-meeting data synchronized.
- When the deployment has customized SSO, leave authentication files and login/settings functions unchanged during unrelated business work. Merge only relevant hunks in shared frontend/router files and document that boundary.
- Keep the morning navigator visually neutral on the whiteboard: shared button rules must not turn every member entry into a primary action, and only the selected member should receive the accent treatment.
- Keep process instances as immutable snapshots of template nodes and parent relations at creation time. Templates are forests: empty parents are parallel roots, siblings are branches, parents must precede children, and required nodes cannot depend on optional nodes. Treat the mind-map editor as a projection of ordered parent keys rather than persisting coordinates. Lock children until the parent is complete and recursively reset descendants when a parent is unchecked. Parent templates inherit downward read-only; every signed-in user with process view access may create a current-team template. Creator edits must remain pending in `process_template_change_requests` until an administrator approves them; approval must compare the base version and atomically publish the proposed nodes. Administrators may edit current-team templates directly, and required nodes drive automatic completion.
- Keep shared date filters initialized to the current month without page-specific overrides.
- Preserve the selected shift range across post-submit calendar refreshes; selecting a new calendar day may reset both range endpoints.
- Keep meeting state locks enforced by the server.
- Keep meeting creation controlled by `meetings.create`, while first-level topic categories and second-level preset maintenance remain administrator-only.
- Keep the forum-style team discussion area searchable and paginated; enforce author/admin edit, announcement, pin, soft-delete, and restore boundaries in the backend.
- Keep Team Moments isolated under the `moments` module and the exact selected organization. Store image bytes in `team_moment_images`, validate MIME signatures and limits, do not inherit ancestor moments, and expose every retained image through the four-tile gallery and keyboard-accessible lightbox. Include the server-validated selected organization in protected image URLs because native `<img>` requests do not send `X-Team-Org-Path`; revalidate that query value against the current session before serving bytes. Version those URLs and return no-store headers so database restore or gray/production switching cannot reuse stale image IDs. Cover six-image create/read/update/delete/restore, parent-admin child-team rendering, exact-team scope, and cache headers with `scripts/team_moments_smoke_test.py` plus `scripts/organization_scope_smoke_test.py`.
- Keep local AI knowledge-base dependencies in a separate service boundary. Reuse Team Loop identity and organization claims, enforce vector-store payload filters before retrieval, require source citations, and follow `docs/KNOWLEDGE_BASE.md` before adding model or vector-database dependencies.
- Keep the full discussion Emoji picker and Chinese data local under `static/vendor/`; do not introduce a CDN dependency.
- Keep Thank You weekly limits and red/black independent scoring semantics. TOP3 word walls live in `team_loop/thanks_insights.py` / `static/thanks-insights.js`, use the ranking scope and source-grounded keywords, and refresh through the Linux weekly timer. Run `scripts/thanks_insights_smoke_test.py`; never reuse stale identity/organization/period popovers.
- Enforce black-score summary/detail visibility in backend responses; frontend hiding alone is insufficient.
- Keep guest access read-only and entirely driven by the reserved `guest` permission template.
- Preserve persistent session revocation, login throttling, optimistic versions, and atomic shift-conflict checks when touching shared write paths.

## Validate

Run at minimum:

```powershell
python -m compileall -q server.py team_loop scripts
python scripts\team_maps_smoke_test.py
python scripts\releases_smoke_test.py
node scripts\release_planning_test.mjs
node scripts\release_timeline_test.mjs
node --check static\releases.js
python scripts\process_flow_smoke_test.py
python scripts\organization_scope_smoke_test.py
python scripts\sso_smoke_test.py
python scripts\sso_pool_smoke_test.py
python scripts\morning_retention_smoke_test.py
python scripts\morning_followup_smoke_test.py
python scripts\forum_smoke_test.py
python scripts\proxy_smoke_test.py
python scripts\concurrency_smoke_test.py
node --check static\app.js
git diff --check
```

Then test the affected API and UI states. For frontend work, inspect desktop and narrow layouts, long text, empty data, repeated clicks, error feedback, and role-restricted controls.

For database or deployment changes, deploy Gray and test against its isolated snapshot before production promotion:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy.ps1 -Action Gray
python scripts\safety_feature_test.py --base-url http://127.0.0.1:8001 --database data\deploy\gray\weekly_team_gray.db
```

For 100-person list and density checks, run the scale seed only after the Gray snapshot is ready:

```powershell
python scripts\seed_scale_mock.py --dry-run
python scripts\seed_scale_mock.py
```

Never run the scale seed against production, promote its database, or commit its database and backup files.

Do not promote or push unless the user explicitly asks.

## Update documentation

Update documentation in the same change when behavior, commands, permissions, API contracts, schema, or deployment steps change:

- User behavior: `docs/USER_GUIDE.md`
- Architecture and extension rules: `docs/DEVELOPMENT.md`
- Endpoints: `docs/API.md`
- Tables, migration, backup: `docs/DATABASE.md`
- Deployment and operations: `docs/DEPLOYMENT.md`
- Common failures: `docs/TROUBLESHOOTING.md`

Keep `README.md` concise and use it as the entry point rather than duplicating all details.

## Release

Linux is the default runtime. Use the `.sh` wrappers / `scripts/linux_service.py` for background lifecycle management and isolated gray releases; preserve Windows scripts as compatibility entry points. Read `docs/LINUX_DEPLOYMENT.md` and run `python3 scripts/linux_service_smoke_test.py` for runtime changes. Do not start test instances against production databases.

Meeting workspace changes must follow `docs/MEETING_WORKSPACE.md`. Keep rendering and document export in the dedicated meeting modules, preserve organization and read-only guards, and run `node scripts/meeting_minutes_test.mjs`. Do not alter remote-customized SSO while changing meetings.

When authorized to publish:

1. Confirm only intended files are modified.
2. Run the validation suite.
3. Stage explicit paths.
4. Commit with a concise behavior-oriented message.
5. Push the requested branch.
6. Report the commit, branch, validation, and environment status.

Do not include databases, backups, runtime logs, screenshots with real employee data, credentials, or gray test records.
