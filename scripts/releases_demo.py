"""Run a standalone local release demo with a fresh, disposable database."""
import argparse
import os
from pathlib import Path
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8026)
    port = parser.parse_args().port
    directory = Path(tempfile.mkdtemp(prefix="team-loop-releases-"))
    os.environ.update(TEAM_LOOP_DATA_DIR=str(directory), TEAM_LOOP_DB_PATH=str(directory/"demo.db"),
                      TEAM_LOOP_BACKUP_DIR=str(directory/"backups"), TEAM_LOOP_ENV="gray")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import server
    from team_loop.release_excel import read_workbook, workbook, ROUTES
    from team_loop.release_example import example
    from team_loop.release_import import Importer
    server.init_db()
    sheets = read_workbook(workbook(example(scale=True)))
    with server.connect() as db:
        org = next(unit["id"] for unit in server.organization_rows(db) if unit["path"] == "ess")
        report = Importer(db, org, True).run(sheets)
        if report["invalid"]:
            raise ValueError(report["errors"])
    with server.BoundedThreadingHTTPServer(("127.0.0.1", port), server.Handler) as httpd:
        print(f"{len(sheets[ROUTES])} routes: http://127.0.0.1:{port}/org/ess?view=releases", flush=True)
        httpd.serve_forever()


if __name__ == "__main__":
    main()
