CREATE TABLE IF NOT EXISTS team_read_grants (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    org_id INTEGER NOT NULL REFERENCES org_units(id) ON DELETE CASCADE,
    module TEXT NOT NULL CHECK(module IN ('members','releases')),
    PRIMARY KEY (user_id, org_id, module)
);
