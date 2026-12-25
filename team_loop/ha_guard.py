"""Linux SQLite admission shared by the compatibility workers and HA CLI."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys


def state_dir(database):
    return database.with_name(database.name + ".ha")


def boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def identity(database):
    directory = state_dir(database)
    if directory.is_symlink() or database.is_symlink():
        raise RuntimeError("主备路径不能使用符号链接")
    node = json.loads((directory / "node.json").read_text())
    if node["database"] != str(database.resolve()):
        raise RuntimeError("主备配置与数据库路径不匹配")
    return node


@contextmanager
def lock(directory, name, *, shared=False):
    if sys.platform != "linux":
        raise RuntimeError("双机模式仅支持 Linux")
    import fcntl

    with (directory / (name + ".lock")).open("rb") as handle:
        try:
            fcntl.flock(handle, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("操作冲突，请先停止本机写入服务或等待当前操作结束") from exc
        yield


@contextmanager
def write_access(database):
    setting = os.getenv("TEAM_LOOP_HA", "0")
    if setting not in ("0", "1"):
        raise RuntimeError("TEAM_LOOP_HA 必须为 0 或 1")
    directory = state_dir(database)
    if setting == "0" and not os.path.lexists(directory):
        yield False
        return
    with lock(directory, "writer", shared=True):
        identity(database)
        if (directory / "role").read_text().strip() != "primary " + boot_id() or not database.is_file():
            raise RuntimeError("只允许已授权的主节点写入，数据库必须存在")
        yield True
