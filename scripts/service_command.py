"""Select the executable before forking a service or freezing a gray release."""
import os
from pathlib import Path
import shutil
import subprocess
import sys


def service_command(root: Path, development=False) -> list[str]:
    backend = os.environ.get("TEAM_LOOP_BACKEND", "rust")
    if backend not in {"rust", "python"}:
        raise RuntimeError("TEAM_LOOP_BACKEND 仅支持 rust 或 python")
    # Old release snapshots only contain the Python entry point.
    if backend == "python" or sys.platform == "win32" or not (root / "Cargo.toml").exists():
        return [sys.executable, "-u", str(root / "server.py")]
    frozen = root / "bin/team-loop"
    if frozen.is_file():
        return [str(frozen)]
    target = root / "target"
    executable = target / ("debug" if development else "release") / "team-loop"
    sources = [root / "Cargo.toml", root / "Cargo.lock", root / "team_loop/schema_columns.json",
               root / "team_loop/default_settings.json", root / "team_loop/module_catalog.json",
               root / "team_loop/archive.sql", root / "team_loop/sync_plans.sql", root / "team_loop/thanks_keywords.txt",
               *(root / "src").rglob("*.rs"), *(root / "src").rglob("*.sql")]
    if not executable.is_file() or any(s.stat().st_mtime_ns > executable.stat().st_mtime_ns for s in sources):
        if not shutil.which("cargo"):
            raise RuntimeError("需要 Rust 1.88+ 和 Cargo 构建服务，请先执行 cargo build --release --locked")
        build = ["cargo", "build", "--locked"]
        if not development:
            build.append("--release")
        subprocess.run(build, cwd=root, env=dict(os.environ, CARGO_TARGET_DIR=str(target)), check=True)
    return [str(executable)]
