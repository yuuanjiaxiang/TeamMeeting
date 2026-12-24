CREATE TABLE IF NOT EXISTS rel_feature (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), code TEXT NOT NULL, name TEXT NOT NULL, subsystem TEXT NOT NULL,
        branch TEXT NOT NULL, origin INTEGER NOT NULL REFERENCES rel_node(id), forked_at TEXT, UNIQUE(org,code));
CREATE TABLE IF NOT EXISTS rel_link (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), ticket INTEGER NOT NULL REFERENCES rel_ticket(id), route INTEGER NOT NULL REFERENCES rel_route(id),
        strategy TEXT, verification TEXT, delivery TEXT, verified_at INTEGER REFERENCES rel_node(id),
        delivered_at INTEGER REFERENCES rel_node(id), evidence TEXT, sfds_auto INTEGER NOT NULL DEFAULT 0, UNIQUE(org,ticket,route));
CREATE TABLE IF NOT EXISTS rel_milestone (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), day TEXT NOT NULL, time TEXT NOT NULL, label TEXT NOT NULL,
        version TEXT NOT NULL, note TEXT NOT NULL, deleted_at TEXT);
CREATE TABLE IF NOT EXISTS rel_node (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), trunk TEXT NOT NULL, code TEXT NOT NULL, version TEXT NOT NULL,
        pack_plan TEXT, packed TEXT, test_plan TEXT, tested TEXT, status TEXT, follow_version INTEGER NOT NULL DEFAULT 0, follow_pack_plan INTEGER NOT NULL DEFAULT 0, follow_test_plan INTEGER NOT NULL DEFAULT 0,
        UNIQUE(org,trunk,code), FOREIGN KEY(org,trunk) REFERENCES rel_trunk(org,code));
CREATE TABLE IF NOT EXISTS rel_pair (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), sr_link INTEGER NOT NULL REFERENCES rel_link(id), issue_link INTEGER NOT NULL REFERENCES rel_link(id),
        UNIQUE(org,sr_link,issue_link));
CREATE TABLE IF NOT EXISTS rel_revision (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), feature INTEGER NOT NULL REFERENCES rel_feature(id), code TEXT NOT NULL, sfds_no TEXT, sfds_manual INTEGER NOT NULL DEFAULT 0,
        UNIQUE(org,feature,code));
CREATE TABLE IF NOT EXISTS rel_route (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), revision INTEGER NOT NULL REFERENCES rel_revision(id),
        target INTEGER NOT NULL REFERENCES rel_node(id), plan TEXT, merged TEXT,
        planned INTEGER NOT NULL DEFAULT 1, confirmed INTEGER NOT NULL DEFAULT 0,
        feature_test_plan TEXT, sfds_scope TEXT, UNIQUE(org,revision,target));
CREATE TABLE IF NOT EXISTS rel_sfds (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), number TEXT NOT NULL, document TEXT NOT NULL, UNIQUE(org,number));
CREATE TABLE IF NOT EXISTS rel_sfds_sync (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), last_success TEXT, last_attempt TEXT, error TEXT, stats TEXT, UNIQUE(org));
CREATE TABLE IF NOT EXISTS rel_strategy (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), name TEXT NOT NULL, UNIQUE(org,name));
CREATE TABLE IF NOT EXISTS rel_ticket (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), kind TEXT NOT NULL, source TEXT NOT NULL, number TEXT NOT NULL,
        title TEXT NOT NULL, progress TEXT, sfds_auto INTEGER NOT NULL DEFAULT 0, UNIQUE(org,kind,source,number));
CREATE TABLE IF NOT EXISTS rel_trunk (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), code TEXT NOT NULL, name TEXT NOT NULL, inherit_from INTEGER REFERENCES org_units(id), follow_name INTEGER NOT NULL DEFAULT 0, UNIQUE(org,code));
CREATE TABLE IF NOT EXISTS rel_version (
        org INTEGER PRIMARY KEY REFERENCES org_units(id), revision INTEGER NOT NULL);
-- indexes
CREATE INDEX IF NOT EXISTS rel_calendar ON rel_node(org,pack_plan,packed);
CREATE INDEX IF NOT EXISTS rel_feature_schedule
        ON rel_route(org,feature_test_plan) WHERE feature_test_plan IS NOT NULL;
CREATE INDEX IF NOT EXISTS rel_feature_version ON rel_revision(org,code);
CREATE INDEX IF NOT EXISTS rel_inherited_trunks
        ON rel_trunk(inherit_from,org) WHERE inherit_from IS NOT NULL;
CREATE INDEX IF NOT EXISTS rel_main_version ON rel_node(org,version);
CREATE UNIQUE INDEX IF NOT EXISTS rel_milestone_dates
        ON rel_milestone(org,day,time,label,version) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS rel_origin ON rel_feature(org,origin);
CREATE INDEX IF NOT EXISTS rel_package ON rel_route(org,target,confirmed,planned);
CREATE INDEX IF NOT EXISTS rel_plan_key ON rel_node(org,trunk,version);
CREATE INDEX IF NOT EXISTS rel_route_links ON rel_link(org,route,ticket);
CREATE INDEX IF NOT EXISTS rel_ticket_links ON rel_link(org,ticket,route);
CREATE INDEX IF NOT EXISTS rel_ticket_number ON rel_ticket(org,kind,number);
CREATE INDEX IF NOT EXISTS rel_transfer_date ON rel_node(
        org,coalesce(test_plan,tested,packed,pack_plan));
