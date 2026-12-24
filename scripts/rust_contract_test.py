"""Run Team Loop HTTP contracts on a Rust listener with disposable SQLite fixtures."""
import http.server
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(os.environ.get("TEAM_LOOP_TEST_BIN", ROOT / "target/debug/team-loop")).resolve()
SUITES = ("feedback", "proxy", "team_moments", "organization_scope", "member_switch", "meeting_participants",
          "meeting_batch", "thanks_insights", "team_maps", "releases", "sfds_binding", "process_flow", "forum",
          "morning_retention", "morning_followup", "sso", "performance", "concurrency")


class RustServer:
    """Only replace the application listener. Fake OAuth providers stay local Python fixtures."""
    def __init__(self, address, handler, **kwargs):
        assert address == ("127.0.0.1", 0)
        self.max_workers = int(os.environ.get("TEAM_LOOP_HTTP_MAX_WORKERS","64"))
        assert Path(os.environ["TEAM_LOOP_DB_PATH"]).is_file()
        self.child = subprocess.Popen([BINARY, "--port", "0"], cwd=ROOT,
                                      stdout=subprocess.PIPE, text=True,
                                      env=dict(os.environ, TEAM_LOOP_PYTHON=sys.executable))
        try:
            for line in self.child.stdout:
                if line.startswith("Team Loop Rust listening on "):
                    self.server_port = int(line.strip().rsplit(":", 1)[-1])
                    break
            else:
                raise RuntimeError("Rust service failed to start")
            with urlopen(f"http://127.0.0.1:{self.server_port}/api/health", timeout=5) as r:
                assert json.load(r)["engine"] == "rust"
        except BaseException:
            self.shutdown()
            raise

    def serve_forever(self):
        self.child.wait()

    def shutdown(self):
        if self.child.poll() is None:
            self.child.terminate()
            self.child.wait(timeout=10)

    def server_close(self):
        self.shutdown()
        self.child.stdout.close()


def suite(name):
    original = http.server.ThreadingHTTPServer

    class Listener(original):
        def __new__(cls, addr, handler, *args, **kwargs):
            if any(t.__module__ == "team_loop.handler" for t in handler.__mro__):
                return RustServer(addr, handler, **kwargs)
            return super().__new__(cls)

    http.server.ThreadingHTTPServer = Listener
    path = ROOT / "scripts" / f"{name}_smoke_test.py"
    sys.argv = [str(path)]
    runpy.run_path(str(path), run_name="__main__")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--suite"]:
        suite(sys.argv[2])
    else:
        failed = []
        for test in sys.argv[1:] or SUITES:
            assert test in SUITES
            print("Running", test, flush=True)
            if subprocess.run([sys.executable, __file__, "--suite", test], cwd=ROOT, timeout=150).returncode:
                failed.append(test)
        if failed:
            raise SystemExit(f"Failed suites: {failed}")
        print("All Rust HTTP contracts passed.")
