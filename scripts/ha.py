#!/usr/bin/env python3
"""Team Loop Linux 主备运维。跨机隔离必须由运维先在主机外完成。"""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from team_loop.ha_guard import boot_id, identity, lock, state_dir, write_access

SCHEMA = (ROOT / "team_loop/schema_columns.json").read_bytes()
PROTOCOL = 1
BLOCK = 1024 * 1024
SECOND = 10**9


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def option(key, default, low, high):
    value = int(os.getenv("TEAM_LOOP_HA_" + key, str(default)))
    require(low <= value <= high, f"TEAM_LOOP_HA_{key} 超出范围 {low}..{high}")
    return value


def say(**values):
    print(json.dumps(values, ensure_ascii=False))


def sync(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        temp = Path(out.name)
        out.write(value + "\n")
        out.flush()
        os.fsync(out.fileno())
    temp.replace(path)
    sync(path.parent)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as src:
        for part in iter(lambda: src.read(BLOCK), b""):
            digest.update(part)
    return digest.hexdigest()


@contextmanager
def connection(path, mode="ro"):
    require(not path.is_symlink(), "拒绝符号链接数据库")
    with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=10)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if mode != "ro":
            db.execute("PRAGMA synchronous=FULL")
        yield db


def inspect(path):
    with connection(path) as db:
        require(db.execute("PRAGMA integrity_check").fetchone() == ("ok",), "SQLite 完整性检查失败")
        require(db.execute("PRAGMA foreign_key_check").fetchone() is None, "存在失效的外键关联")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        for table, columns in json.loads(SCHEMA).items():
            actual = {row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}
            require(table in tables and actual >= set(columns), f"数据表不完整，请核对版本 {table}")
        require(db.execute("""SELECT count(*) FROM atlas_authority a
            JOIN users u ON a.user_id=u.id
            WHERE a.singleton=1 AND u.active=1 AND u.role='admin'""").fetchone() == (1,),
                "备份缺少有效根管理员")


def copy_db(source, target, *, existing=False):
    # SQLite backup includes committed WAL pages. Only private, new snapshots switch to DELETE.
    deadline = time.monotonic() + 180

    def progress(*_):
        require(time.monotonic() < deadline, "SQLite 快照超时")

    with connection(source) as src, connection(target, "rw" if existing else "rwc") as dst:
        src.backup(dst, pages=512, progress=progress, sleep=0.1)
        if not existing:
            require(dst.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",),
                    "无法生成独立快照")
    sync(target)
    inspect(target)


def fenced(args, peer):
    require(args.peer_fenced == peer, f"必须先隔离对端，确认后指定 --peer-fenced {peer}")


def initialize(args, db, state):
    for value in (args.node, args.peer, args.cluster):
        require(re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", value), "节点名和集群名仅支持字母、数字、_ 和 -")
    require(args.node != args.peer, "节点不能与对端同名")
    if args.role == "primary":
        fenced(args, args.peer)
        inspect(db)
    else:
        require(not db.exists(), "新备机请使用空数据目录，已有主机请通过 demote 降级")
    node = dict(cluster=args.cluster, node=args.node, peer=args.peer, database=str(db))
    # mkdir is exclusive. A partially initialized directory prevents a silent standalone start.
    state.mkdir(mode=0o700)
    sync(state.parent)
    for name in ("writer", "listener", "ops"):
        (state / (name + ".lock")).touch(exist_ok=False)
    (state / "replicas").mkdir()
    (state / "rescue").mkdir()
    publish(state / "node.json", json.dumps(node))
    set_role(state, args.role)
    say(**node, role=args.role)


def set_role(state, role):
    # A new standby generation cannot reuse replicas from a previous time as standby.
    token = boot_id() if role == "primary" else uuid.uuid4().hex
    publish(state / "role", role + " " + token)


def role_of(state):
    role, token = (state / "role").read_text().strip().split(" ")
    if role == "primary":
        uuid.UUID(token)
        return ("primary" if token == boot_id() else "locked"), token
    require(role == "standby" and re.fullmatch("[0-9a-f]{32}", token), "主备角色无效")
    return role, token


def envelope(node, sending):
    source, target = node["node"], node["peer"]
    if not sending:
        source, target = target, source
    return dict(protocol=PROTOCOL, cluster=node["cluster"], source=source, target=target,
                schema=hashlib.sha256(SCHEMA).hexdigest())


def export(db, state, node):
    if "SSH_CONNECTION" in os.environ:
        require(os.getenv("SSH_ORIGINAL_COMMAND") == "team-loop-export", "SSH 仅支持专用快照命令")
    require(not sys.stdout.isatty(), "不能向终端导出二进制数据")
    with write_access(db), tempfile.TemporaryDirectory(dir=state) as temp:
        snapshot = Path(temp) / "snapshot.db"
        started = time.time_ns()
        copy_db(db, snapshot)
        meta = dict(envelope(node, True), created_ns=started,
                    size=snapshot.stat().st_size, sha256=sha256(snapshot))
        sys.stdout.buffer.write(json.dumps(meta).encode("ascii") + b"\n")
        with snapshot.open("rb") as src:
            shutil.copyfileobj(src, sys.stdout.buffer, BLOCK)
        sys.stdout.buffer.flush()


def ssh_command():
    remote = os.environ["TEAM_LOOP_HA_SOURCE"]
    require(re.fullmatch(r"[a-z_][a-z0-9_-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*", remote),
            "SSH 来源必须为 user@host")
    key = Path(os.environ["TEAM_LOOP_HA_KEY"])
    hosts = Path(os.environ["TEAM_LOOP_HA_KNOWN_HOSTS"])
    for path in (key, hosts):
        require(path.is_absolute() and path.is_file() and not path.is_symlink()
                and re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(path)), "无效的 SSH 文件路径")
    require(key.stat().st_mode & 0o077 == 0, "请将拉取专用私钥权限设置为 0600")
    port = option("PORT", 22, 1, 65535)
    return ["ssh", "-F", "/dev/null", "-T", "-n", "-oBatchMode=yes",
            "-oIdentitiesOnly=yes", "-oIdentityAgent=none", "-oStrictHostKeyChecking=yes",
            "-oGlobalKnownHostsFile=/dev/null", "-oUserKnownHostsFile=" + str(hosts),
            "-oClearAllForwardings=yes", "-oConnectTimeout=10", "-oServerAliveInterval=15",
            "-oServerAliveCountMax=3", "-i", str(key), "-p", str(port), "--", remote, "team-loop-export"]


def check_header(meta, node):
    require(isinstance(meta, dict) and all(meta.get(k) == v for k, v in envelope(node, False).items()),
            "快照来源、目标、集群、协议或表结构不匹配")
    require(type(meta["created_ns"]) is int and 10**18 <= meta["created_ns"] < 10**19,
            "快照时间无效")
    require(type(meta["size"]) is int and 0 < meta["size"] <= option("MAX_MB", 1024, 1, 65536) * BLOCK,
            "快照大小超出范围")
    require(isinstance(meta["sha256"], str) and re.fullmatch("[0-9a-f]{64}", meta["sha256"]),
            "无效的快照摘要")
    age = (time.time_ns() - meta["created_ns"]) / SECOND
    require(age >= -30, "快照时间超前，请检查 NTP")
    return max(0, age)


def verify_file(path, meta):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size == meta["size"]
            and sha256(path) == meta["sha256"], "快照长度或 SHA-256 校验失败")
    inspect(path)


def receive(stream, folder, node):
    line = stream.readline(4097)
    require(line.endswith(b"\n") and len(line) <= 4096, "SSH 没有返回有效快照头")
    meta = json.loads(line)
    check_header(meta, node)
    pending = meta["size"]
    with (folder / "snapshot.db").open("xb") as out:
        while pending:
            part = stream.read(min(pending, BLOCK))
            require(part, "快照传输中断")
            pending -= len(part)
            out.write(part)
        out.flush()
        os.fsync(out.fileno())
    require(not stream.read(1), "快照存在额外内容")
    return meta


def download(folder, node):
    def timeout(*_):
        raise TimeoutError("SSH 拉取超时")

    signal.signal(signal.SIGALRM, timeout)
    with subprocess.Popen(ssh_command(), stdout=subprocess.PIPE) as process:
        signal.alarm(240)
        try:
            meta = receive(process.stdout, folder, node)
            require(process.wait() == 0, "SSH 传输失败")
            return meta
        finally:
            signal.alarm(0)
            if process.poll() is None:
                process.kill()


def replicas(state, generation):
    return sorted((p for p in (state / "replicas" / generation).glob("*")
                   if re.fullmatch(r"\d{19}", p.name) and p.is_dir() and not p.is_symlink()),
                  reverse=True)


def pull(state, node, generation):
    keep = option("KEEP", 24, 2, 10000)
    folder = state / "replicas" / generation
    folder.mkdir(exist_ok=True)
    sync(folder.parent)
    previous = replicas(state, generation)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        stage = Path(temp)
        meta = download(stage, node)
        verify_file(stage / "snapshot.db", meta)
        require(check_header(meta, node) <= option("MAX_AGE", 900, 60, 86400), "快照过期")
        stamp = str(meta["created_ns"])
        require(not previous or stamp > previous[0].name, "快照时间重复或倒退")
        publish(stage / "manifest.json", json.dumps(meta))
        stage.rename(folder / stamp)
        sync(folder)
    for old in previous[keep - 1:]:
        shutil.rmtree(old)
    say(received=stamp, source=node["peer"], size=meta["size"], sha256=meta["sha256"])


def load_replica(folder, node):
    meta = json.loads((folder / "manifest.json").read_text())
    age = check_header(meta, node)
    require(str(meta["created_ns"]) == folder.name, "快照标识不一致")
    return meta, age


def status(db, state, node, role, token, check):
    info = dict(node, role=role)
    if role == "standby":
        copies = replicas(state, token)
        info.update(count=len(copies), snapshots=[p.name for p in copies], ready=False)
        if copies:
            latest = copies[0]
            info["latest"] = latest.name
            try:
                meta, age = load_replica(latest, node)
            except (RuntimeError, OSError, ValueError, TypeError, KeyError):
                say(**info)
                raise
            info.update(age_seconds=round(age, 1),
                        created_utc=datetime.fromtimestamp(meta["created_ns"] / SECOND, timezone.utc).isoformat(),
                        sha256=meta["sha256"], fresh=age <= option("MAX_AGE", 900, 60, 86400))
            if check:
                verify_file(latest / "snapshot.db", meta)
                info["ready"] = info["fresh"]
            else:
                del info["ready"]
    else:
        info.update(ready=role == "primary" and db.is_file())
        if check and info["ready"]:
            inspect(db)
    say(**info)
    if check:
        require(info["ready"], "节点未授权、数据库缺失或没有足够新的副本")


def restore(db, state, node, source, digest, action):
    # Only the private stage is edited. Never revoke sessions in the retained evidence.
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = Path(str(db) + suffix)
        require(not path.is_symlink() and (db.exists() or not path.exists()),
                "发现符号链接或孤立 SQLite 文件，请先离线隔离整组文件")
    with tempfile.TemporaryDirectory(dir=state) as temp:
        stage = Path(temp) / "restore.db"
        require(source.is_file() and not source.is_symlink(), "恢复源必须为独立的普通文件")
        require(source.resolve() != db and not any(os.path.lexists(str(source) + suffix)
                for suffix in ("-wal", "-shm", "-journal")), "请选择独立快照，禁止直接复制在线数据库")
        shutil.copyfile(source, stage)
        require(sha256(stage) == digest, "恢复文件 SHA-256 不匹配")
        inspect(stage)
        stamp = datetime.now().isoformat(timespec="seconds")
        with connection(stage, "rw") as dest:
            dest.execute("PRAGMA journal_mode=DELETE")
            dest.execute("UPDATE auth_sessions SET revoked_at=? WHERE revoked_at IS NULL", (stamp,))
            dest.execute("DELETE FROM sso_login_states")
            dest.execute("""INSERT INTO audit_logs(action,entity_type,summary,metadata,created_at)
                VALUES(?, 'database', '双机离线恢复，旧会话已失效', ?, ?)""",
                         ("ha." + action, json.dumps(dict(node=node["node"], peer=node["peer"],
                                                         sha256=digest, source=source.parent.name)), stamp))
            dest.commit()
        inspect(stage)
        sync(stage)
        if db.exists():
            saved = state / "rescue" / f"before-{time.time_ns()}.db"
            copy_db(db, saved)
            sync(saved.parent)
            say(preserved=str(saved), sha256=sha256(saved))
            # SQLite commits the offline copy atomically even when the old DB uses WAL.
            copy_db(stage, db, existing=True)
        else:
            os.replace(stage, db)
            sync(db.parent)
        inspect(db)
    set_role(state, "primary")
    say(node=node["node"], role="primary", action=action, sha256=digest)


def transition(args, db, state, node, role, token):
    if args.command == "demote":
        require(role in ("primary", "locked"), "当前不是主节点")
        set_role(state, "standby")
        say(node=node["node"], role="standby")
        return
    fenced(args, node["peer"])
    if args.command == "resume":
        require(role == "locked", "仅允许重新授权重启后锁定的原主机")
        inspect(db)
        set_role(state, "primary")
        say(node=node["node"], role="primary")
        return
    require(role == "standby", "只有备机可以接管")
    if args.command == "recover":
        require(args.accept_data_loss, "从独立备份恢复必须指定 --accept-data-loss")
        restore(db, state, node, args.file.absolute(), args.sha256, "recover")
        return
    copies = replicas(state, token)
    chosen = next((p for p in copies if p.name == args.snapshot), None)
    require(chosen, "请指定当前备机周期内有效的快照 ID")
    meta, age = load_replica(chosen, node)
    require(args.accept_data_loss or (chosen == copies[0] and age <= option("MAX_AGE", 900, 60, 86400)),
            "快照过期或不是最新，确认数据损失后方可指定 --accept-data-loss")
    source = chosen / "snapshot.db"
    require(source.stat().st_size == meta["size"], "接管快照长度不匹配")
    restore(db, state, node, source, meta["sha256"], "promote")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, help="数据库绝对路径，默认读取 TEAM_LOOP_DB_PATH")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="停机后一次性绑定本机、对端和集群")
    for key in ("node", "cluster", "peer"):
        init.add_argument("--" + key, required=True)
    init.add_argument("--role", choices=("primary", "standby"), required=True)
    init.add_argument("--peer-fenced")
    for key in ("status", "check", "is-primary", "is-standby", "pull", "export", "demote"):
        commands.add_parser(key)
    for key in ("promote", "resume", "recover"):
        parser_for = commands.add_parser(key)
        parser_for.add_argument("--peer-fenced", required=True, help="人工确认已隔离对端，填入其节点名")
        if key != "resume":
            parser_for.add_argument("--accept-data-loss", action="store_true")
        if key == "promote":
            parser_for.add_argument("--snapshot", required=True)
        if key == "recover":
            parser_for.add_argument("--file", type=Path, required=True)
            parser_for.add_argument("--sha256", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    require(sys.platform == "linux", "仅支持 Linux")
    db = args.database or Path(os.getenv("TEAM_LOOP_DB_PATH") or
                               Path(os.getenv("TEAM_LOOP_DATA_DIR") or ROOT / "data") / "weekly_team.db")
    require(db.is_absolute() and not db.is_symlink(), "请指定无符号链接的数据库绝对路径")
    db = db.resolve()
    state = state_dir(db)
    if args.command == "init":
        return initialize(args, db, state)
    node = identity(db)
    if args.command in ("is-primary", "is-standby"):
        role, _ = role_of(state)
        if role != args.command[3:] or (role == "primary" and not db.is_file()):
            sys.exit(1)
        return
    with lock(state, "ops"):
        role, token = role_of(state)
        if args.command in ("check", "status"):
            status(db, state, node, role, token, args.command == "check")
        elif args.command == "export":
            require(role == "primary", "仅主机可以导出")
            export(db, state, node)
        elif args.command == "pull":
            require(role == "standby", "仅备机可以拉取")
            pull(state, node, token)
        else:
            with lock(state, "writer"):
                transition(args, db, state, node, role, token)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
        sys.exit(f"主备操作失败 {error}")
