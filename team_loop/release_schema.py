"""Version records are local to one selected team; a route is one revision in one package."""

TABLES = {
    "trunk": "code TEXT NOT NULL, name TEXT NOT NULL, UNIQUE(org,code)",
    "node": """trunk TEXT NOT NULL, code TEXT NOT NULL, version TEXT NOT NULL,
        pack_plan TEXT, packed TEXT, test_plan TEXT, tested TEXT, status TEXT,
        UNIQUE(org,trunk,code), FOREIGN KEY(org,trunk) REFERENCES rel_trunk(org,code)""",
    "feature": """code TEXT NOT NULL, name TEXT NOT NULL, subsystem TEXT NOT NULL,
        branch TEXT NOT NULL, origin INTEGER NOT NULL REFERENCES rel_node(id), forked_at TEXT, UNIQUE(org,code)""",
    "revision": """feature INTEGER NOT NULL REFERENCES rel_feature(id), code TEXT NOT NULL,
        UNIQUE(org,feature,code)""",
    "route": """revision INTEGER NOT NULL REFERENCES rel_revision(id),
        target INTEGER NOT NULL REFERENCES rel_node(id), plan TEXT, merged TEXT,
        planned INTEGER NOT NULL DEFAULT 1, confirmed INTEGER NOT NULL DEFAULT 0,
        feature_test_plan TEXT, UNIQUE(org,revision,target)""",
    "ticket": """kind TEXT NOT NULL, source TEXT NOT NULL, number TEXT NOT NULL,
        title TEXT NOT NULL, progress TEXT, UNIQUE(org,kind,source,number)""",
    "link": """ticket INTEGER NOT NULL REFERENCES rel_ticket(id), route INTEGER NOT NULL REFERENCES rel_route(id),
        strategy TEXT, verification TEXT, delivery TEXT, verified_at INTEGER REFERENCES rel_node(id),
        delivered_at INTEGER REFERENCES rel_node(id), evidence TEXT, UNIQUE(org,ticket,route)""",
    "pair": """sr_link INTEGER NOT NULL REFERENCES rel_link(id), issue_link INTEGER NOT NULL REFERENCES rel_link(id),
        UNIQUE(org,sr_link,issue_link)""",
    "strategy": "name TEXT NOT NULL, UNIQUE(org,name)",
}


def ensure_release_schema(conn):
    """Repair a pre-release/partially upgraded database before opening a request snapshot."""
    expected = {"rel_"+name for name in TABLES} | {"rel_version"}
    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name GLOB 'rel_*'")}
    if (expected <= present
            and any(r[1] == "feature_test_plan" for r in conn.execute("PRAGMA table_info(rel_route)"))
            and any(r[1] == "forked_at" for r in conn.execute("PRAGMA table_info(rel_feature)"))):
        return
    # Check columns again under a writer lock. Concurrent first requests may both
    # observe a missing table, but only one of them should run ALTER TABLE.
    conn.execute("BEGIN IMMEDIATE")
    create_release_tables(conn)
    conn.commit()


def create_release_tables(conn):
    for table, fields in TABLES.items():
        conn.execute(f"""CREATE TABLE IF NOT EXISTS rel_{table} (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), {fields})""")
    if not any(r[1] == "feature_test_plan" for r in conn.execute("PRAGMA table_info(rel_route)")):
        conn.execute("ALTER TABLE rel_route ADD COLUMN feature_test_plan TEXT")
    if not any(r[1] == "forked_at" for r in conn.execute("PRAGMA table_info(rel_feature)")):
        conn.execute("ALTER TABLE rel_feature ADD COLUMN forked_at TEXT")
    missing_serial = not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rel_version'").fetchone()
    conn.execute("""CREATE TABLE IF NOT EXISTS rel_version (
        org INTEGER PRIMARY KEY REFERENCES org_units(id), revision INTEGER NOT NULL)""")
    if missing_serial:
        # A restored database with existing records must not accept stale preview
        # tokens from a previous copy. Keep the new serial within JS safe integers.
        conn.execute("""INSERT INTO rel_version(org,revision)
            SELECT org, 1+(random() & 4503599627370495) FROM
            (SELECT org FROM rel_node UNION SELECT org FROM rel_strategy)""")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_package ON rel_route(org,target,confirmed,planned)")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_route_links ON rel_link(org,route,ticket)")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_ticket_number ON rel_ticket(org,kind,number)")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_calendar ON rel_node(org,pack_plan,packed)")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_plan_key ON rel_node(org,trunk,version)")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_main_version ON rel_node(org,version)")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_feature_version ON rel_revision(org,code)")
    conn.execute("""CREATE INDEX IF NOT EXISTS rel_feature_schedule
        ON rel_route(org,feature_test_plan) WHERE feature_test_plan IS NOT NULL""")
    conn.execute("""CREATE INDEX IF NOT EXISTS rel_transfer_date ON rel_node(
        org,coalesce(test_plan,tested,packed,pack_plan))""")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_origin ON rel_feature(org,origin)")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_ticket_links ON rel_link(org,ticket,route)")
