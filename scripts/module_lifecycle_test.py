"""Retired module permissions remain stored but never grant unavailable features."""
import json
import os
from pathlib import Path
import sys
import tempfile


def main():
    with tempfile.TemporaryDirectory(prefix='team-loop-module-lifecycle-') as folder:
        os.environ.update(TEAM_LOOP_DATA_DIR=folder, TEAM_LOOP_DB_PATH=str(Path(folder) / 'test.db'),
                          TEAM_LOOP_BACKUP_DIR=str(Path(folder) / 'backups'), TEAM_LOOP_ENV='gray')
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import server as app
        app.init_db()
        retired, known = 'retired-test-module', 'members'
        assert known in app.MODULE_KEYS
        assert retired not in app.MODULE_KEYS
        with app.connect() as conn:
            user = dict(conn.execute("SELECT * FROM users WHERE username='user'").fetchone())
            admin = dict(conn.execute("SELECT * FROM users WHERE username='admin'").fetchone())
            for kind in (app.GUEST_USER_TYPE_KEY, user['user_type']):
                conn.execute('''INSERT INTO module_permissions
                    (user_type_key,module_key,can_view,can_create,can_edit,can_delete,updated_at)
                    VALUES (?,?,1,1,1,1,'fixture')''', (kind, retired))
                conn.execute('''UPDATE module_permissions SET can_view=1
                    WHERE user_type_key=? AND module_key=?''', (kind, known))
            before = [tuple(row) for row in conn.execute(
                'SELECT * FROM module_permissions WHERE module_key=? ORDER BY user_type_key', (retired,))]
        app.init_db()
        for identity in (None, user, admin):
            permissions = app.permissions_for(identity)
            assert retired not in permissions['modules']
            assert retired not in permissions['operations']
            assert known in permissions['modules']
            assert set(permissions['operations']) <= set(app.MODULE_KEYS)
        guest = app.permissions_for(None)
        assert not any(actions[action] for actions in guest['operations'].values()
                       for action in ('create', 'edit', 'delete'))
        with app.connect() as conn:
            after = [tuple(row) for row in conn.execute(
                'SELECT * FROM module_permissions WHERE module_key=? ORDER BY user_type_key', (retired,))]
            assert after == before
            assert conn.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
        print(json.dumps({'retired_permissions_hidden': True, 'guest_read_only': True,
                          'active_modules_unchanged': True, 'stored_permissions_preserved': True}))


if __name__ == '__main__':
    main()
