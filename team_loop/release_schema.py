"""Version records are local to one selected team; a route is one revision in one package."""

TABLES = {
    "trunk": "code TEXT NOT NULL, name TEXT NOT NULL, UNIQUE(org,code)",
    "node": """trunk TEXT NOT NULL, code TEXT NOT NULL, version TEXT NOT NULL,
        pack_plan TEXT, packed TEXT, test_plan TEXT, tested TEXT, status TEXT,
        UNIQUE(org,trunk,code), FOREIGN KEY(org,trunk) REFERENCES rel_trunk(org,code)""",
    "feature": """code TEXT NOT NULL, name TEXT NOT NULL, subsystem TEXT NOT NULL,
        branch TEXT NOT NULL, origin INTEGER NOT NULL REFERENCES rel_node(id), UNIQUE(org,code)""",
    "revision": """feature INTEGER NOT NULL REFERENCES rel_feature(id), code TEXT NOT NULL,
        UNIQUE(org,feature,code)""",
    "route": """revision INTEGER NOT NULL REFERENCES rel_revision(id),
        target INTEGER NOT NULL REFERENCES rel_node(id), plan TEXT, merged TEXT,
        planned INTEGER NOT NULL DEFAULT 1, confirmed INTEGER NOT NULL DEFAULT 0,
        UNIQUE(org,revision,target)""",
    "ticket": """kind TEXT NOT NULL, source TEXT NOT NULL, number TEXT NOT NULL,
        title TEXT NOT NULL, progress TEXT, UNIQUE(org,kind,source,number)""",
    "link": """ticket INTEGER NOT NULL REFERENCES rel_ticket(id), route INTEGER NOT NULL REFERENCES rel_route(id),
        strategy TEXT, verification TEXT, delivery TEXT, verified_at INTEGER REFERENCES rel_node(id),
        delivered_at INTEGER REFERENCES rel_node(id), evidence TEXT, UNIQUE(org,ticket,route)""",
    "strategy": "name TEXT NOT NULL, UNIQUE(org,name)",
}


def create_release_tables(conn):
    for table, fields in TABLES.items():
        conn.execute(f"""CREATE TABLE IF NOT EXISTS rel_{table} (
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES org_units(id), {fields})""")
    conn.execute("""CREATE TABLE IF NOT EXISTS rel_version (
        org INTEGER PRIMARY KEY REFERENCES org_units(id), revision INTEGER NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_package ON rel_route(org,target,confirmed,planned)")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_route_links ON rel_link(org,route,ticket)")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_calendar ON rel_node(org,pack_plan,packed)")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_plan_key ON rel_node(org,trunk,version)")
    conn.execute("""CREATE INDEX IF NOT EXISTS rel_transfer_date ON rel_node(
        org,coalesce(test_plan,tested,packed,pack_plan))""")
    conn.execute("CREATE INDEX IF NOT EXISTS rel_origin ON rel_feature(org,origin)")
