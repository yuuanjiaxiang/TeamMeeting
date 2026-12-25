#!/usr/bin/env python3
"""Two local nodes with disposable databases. Substitute only the SSH transport."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, build_opener
import uuid

ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(os.getenv("TEAM_LOOP_TEST_BIN", ROOT / "target/debug/team-loop")).resolve()
PYTHON = sys.executable
ADMIN = [PYTHON, "scripts/ha.py"]


def run(node, *command, fail=False, **extra):
    result = subprocess.run(command, env={**node, **extra}, cwd=ROOT, capture_output=True, timeout=25)
    assert (result.returncode != 0) == fail, (command, result.returncode, result.stderr[-500:])
    return result.stdout


def ha(node, *args, **options):
    return run(node, *ADMIN, *args, **options)


def info(node, action="status"):
    return json.loads(ha(node, action))


def database(node):
    return Path(node["TEAM_LOOP_DB_PATH"])


def state(node):
    return Path(str(database(node)) + ".ha")


def make_node(folder, name):
    data = folder / name
    data.mkdir()
    peer = "a" if name == "b" else "b"
    return dict({k: v for k, v in os.environ.items() if not k.startswith(("TEAM_LOOP_", "SSH_"))},
                PATH=str(folder) + os.pathsep + os.environ["PATH"],
                TEAM_LOOP_DATA_DIR=str(data), TEAM_LOOP_DB_PATH=str(data / "test.db"),
                TEAM_LOOP_HA="1", TEAM_LOOP_HA_KEEP="2", TEAM_LOOP_HA_SOURCE="test@" + peer,
                TEAM_LOOP_HA_KNOWN_HOSTS=str(folder / "hosts"), TEAM_LOOP_HA_KEY=str(folder / "key"),
                TEAM_LOOP_PYTHON=PYTHON, TEST_FILE=str(folder / "wire"))


@contextmanager
def listener(node):
    proc = subprocess.Popen([BINARY, "--port", "0"], cwd=ROOT, env=node, stdout=subprocess.PIPE, text=True)
    try:
        line = proc.stdout.readline()
        assert "Team Loop Rust listening" in line, line
        api = "http://" + line.split()[-1] + "/api/health"
        with build_opener(ProxyHandler({})).open(api, timeout=5) as r:
            assert json.load(r)["database"] == "ok"
        yield api.removesuffix("/api/health")
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def check_blocked(node):
    for cmd in ([BINARY, "--migrate-only"], [BINARY, "--thanks-analysis"], [BINARY, "--port", "0"],
                [PYTHON, "server.py", "--migrate-only"], [PYTHON, "scripts/linux_service.py", "rollback"],
                [PYTHON, "-c", "from team_loop.common import connect\nwith connect(): pass"]):
        run(node, *cmd, fail=True)
    ha(node, "is-primary", fail=True)


def exercise(folder):
    a, b = make_node(folder, "a"), make_node(folder, "b")
    key, wire = folder / "key", folder / "wire"
    key.touch(mode=0o600)
    (folder / "hosts").touch()
    ssh = folder / "ssh"
    ssh.write_text("""#!/bin/sh
case "$*" in
    *StrictHostKeyChecking=yes*UserKnownHostsFile=*team-loop-export) ;;
    *) exit 70 ;;
esac
cat "$TEST_FILE"
exit "$TEST_EXIT"
""")
    ssh.chmod(0o700)
    a["TEST_EXIT"] = b["TEST_EXIT"] = "0"
    run(a, BINARY, "--migrate-only", fail=True)
    assert not database(a).exists()
    run(a, BINARY, "--migrate-only", TEAM_LOOP_HA="0")
    init = ("init", "--cluster", "drill", "--node", "a", "--peer", "b", "--role", "primary")
    ha(a, *init, fail=True)
    ha(a, *init, "--peer-fenced", "b")
    ha(b, "init", "--cluster", "drill", "--node", "b", "--peer", "a", "--role", "standby")
    check_blocked(b)
    assert not database(b).exists()
    ha(b, "check", fail=True)
    ha(b, "export", fail=True)
    ha(a, "pull", fail=True)
    ha(a, "export", fail=True, SSH_CONNECTION="test", SSH_ORIGINAL_COMMAND="unrelated")
    run(a, BINARY, "--host", "0.0.0.0", fail=True)
    run(a, PYTHON, "-c", "from team_loop.common import connect\nwith connect() as db: "
        "assert db.execute('PRAGMA synchronous').fetchone()[0] == 2")
    with listener(a):
        ha(a, "demote", fail=True)
        run(a, BINARY, "--port", "0", fail=True)
        run(a, BINARY, "--thanks-analysis")
        with closing(sqlite3.connect(database(a))) as live:
            live.execute("PRAGMA wal_autocheckpoint=0")
            live.execute("INSERT INTO rel_sfds(org,number,document) SELECT id,'STAR-42','{}' FROM org_units LIMIT 1")
            live.execute("""INSERT INTO auth_sessions(token_hash,user_id,created_at,last_seen_at,expires_at)
                          VALUES('session',1,'2026','2026','2099')""")
            live.execute("INSERT INTO sso_login_states VALUES('state','n','v','r','','2026','2099',NULL)")
            live.commit()
            assert Path(str(database(a)) + "-wal").stat().st_size > 0
            packet = ha(a, "export")
            wire.write_bytes(packet)
            ha(b, "pull")
            first = info(b, "check")["latest"]
            header, contents = packet.split(b"\n", 1)
            meta = json.loads(header)

            def frame(**changes):
                return json.dumps({**meta, **changes}).encode() + b"\n" + contents

            for bad in (packet, packet[:-12], packet + b"x", frame(cluster="other"), frame(target="c"),
                        frame(sha256="1" * 64), frame(size=10**15), frame(schema="unknown"),
                        frame(created_ns=time.time_ns() + 90 * 10**9), frame(created_ns=time.time_ns() - 901 * 10**9)):
                wire.write_bytes(bad)
                ha(b, "pull", fail=True)
                assert info(b)["latest"] == first
            wire.write_bytes(ha(a, "export"))
            ha(b, "pull", fail=True, TEST_EXIT="1")
            assert info(b)["latest"] == first
            ha(b, "pull")
            wire.write_bytes(ha(a, "export"))
            ha(b, "pull")
            latest = info(b, "check")
            assert latest["count"] == 2
    # Simulate a reboot and verify it cannot silently restore primary authority.
    (state(a) / "role").write_text("primary " + str(uuid.uuid4()))
    check_blocked(a)
    ha(a, "resume", "--peer-fenced", "wrong", fail=True)
    ha(a, "resume", "--peer-fenced", "b")
    ha(a, "demote")
    check_blocked({**a, "TEAM_LOOP_HA": "0"})
    copies = sorted((state(b) / "replicas").glob("*/*"))
    promote = ("promote", "--peer-fenced", "a", "--snapshot")
    ha(b, *promote, copies[0].name, fail=True)
    ha(b, "promote", "--snapshot", latest["latest"], fail=True)
    ha(b, "promote", "--peer-fenced", "wrong", "--snapshot", latest["latest"], fail=True)
    chosen = copies[-1]
    source = chosen / "snapshot.db"
    source.write_bytes(contents[:-1])
    ha(b, "check", fail=True)
    ha(b, *promote, chosen.name, "--accept-data-loss", fail=True)
    assert not database(b).exists()
    source.write_bytes(wire.read_bytes().split(b"\n", 1)[1])
    manifest = chosen / "manifest.json"
    meta = json.loads(manifest.read_text())
    old_time = time.time_ns() - 901 * 10**9
    manifest.write_text("{}")
    assert copies[0].name in json.loads(ha(b, "status", fail=True))["snapshots"]
    ha(b, *promote, chosen.name, "--accept-data-loss", fail=True)
    manifest.write_text(json.dumps({**meta, "created_ns": old_time}))
    aged = chosen.rename(chosen.with_name(str(old_time)))
    # Temporarily hide the second copy to test the freshness gate by itself.
    other = copies[0].rename(copies[0].with_name(".hidden"))
    ha(b, "check", fail=True)
    ha(b, *promote, aged.name, fail=True)
    other.rename(copies[0])
    aged.rename(chosen)
    manifest.write_text(json.dumps(meta))
    ha(b, *promote, latest["latest"])
    with closing(sqlite3.connect(database(b))) as db:
        assert db.execute("SELECT number FROM rel_sfds").fetchone() == ("STAR-42",)
        assert db.execute("SELECT revoked_at FROM auth_sessions").fetchone()[0]
        assert db.execute("SELECT count(*) FROM sso_login_states").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM audit_logs WHERE action='ha.promote'").fetchone() == (1,)
        db.execute("UPDATE rel_sfds SET number='STAR-43'")
        db.commit()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == meta["sha256"]
    with listener(b):
        wire.write_bytes(ha(b, "export"))
        ha(a, "pull")
    ha(b, "demote")
    assert info(b)["count"] == 0
    ha(b, *promote, latest["latest"], "--accept-data-loss", fail=True)
    ha(a, "promote", "--peer-fenced", "b", "--snapshot", info(a, "check")["latest"])
    saved, = (state(a) / "rescue").glob("*.db")
    with closing(sqlite3.connect(database(a))) as active, closing(sqlite3.connect(saved)) as original:
        assert active.execute("SELECT number FROM rel_sfds").fetchone() == ("STAR-43",)
        assert original.execute("SELECT number FROM rel_sfds").fetchone() == ("STAR-42",)
    ha(a, "demote")
    recover = ("recover", "--peer-fenced", "b", "--file", saved, "--sha256")
    digest = hashlib.sha256(saved.read_bytes()).hexdigest()
    ha(a, *recover, digest, fail=True)
    ha(a, *recover, "0" * 64, "--accept-data-loss", fail=True)
    invalid = folder / "invalid.db"
    invalid.write_bytes(saved.read_bytes())
    with closing(sqlite3.connect(invalid)) as bad:
        bad.execute("UPDATE users SET active=0 WHERE id=1")
        bad.commit()
    ha(a, "recover", "--file", invalid, "--sha256", hashlib.sha256(invalid.read_bytes()).hexdigest(),
       "--peer-fenced", "b", "--accept-data-loss", fail=True)
    ha(a, *recover, digest, "--accept-data-loss")
    assert info(a, "check")["role"] == "primary"
    with listener(a) as url:
        run(a, PYTHON, "scripts/safety_feature_test.py", "--base-url", url, "--database", database(a))
    print("PASS WAL replication, transport failures, corruption, role gates, reboot, takeover, failback, recovery")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="teamloop-ha-") as folder:
        exercise(Path(folder))
