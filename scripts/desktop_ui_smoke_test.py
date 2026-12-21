"""Optional headless Chromium smoke test. Uses a fresh, disposable Rust database."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from playwright.sync_api import expect, sync_playwright

from rust_contract_test import BINARY, ROOT, RustServer


def exercise(page, base):
    errors = []
    writes = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda req: writes.append(req.url) if req.method != "GET" else None)
    page.set_default_timeout(30000)
    expect.set_options(timeout=15000)
    response = page.request.post(base + "/api/login", data={"username": "admin", "password": "admin123"})
    assert response.ok, response.status
    org = response.json()["organization"]["selected"]
    loc = page.locator

    def visit(view):
        page.goto(f"{base}{org['route']}?view={view}", wait_until="domcontentloaded")
        expect(loc(f"#{view}.active")).to_be_visible()
        expect(loc("#nav [aria-current=page]")).to_have_count(1)

    visit("members")
    expect(loc("#memberList .member-card").first).to_be_visible()
    for width, height, columns in [(1024, 768, 2), (1440, 900, 4), (2560, 1440, 8), (1920, 1080, 6)]:
        page.set_viewport_size({"width": width, "height": height})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert loc("#memberList").evaluate(
            "el => getComputedStyle(el).gridTemplateColumns.split(' ').length"
        ) == columns
        assert loc(".member-account").evaluate_all("items => items.every(el => el.scrollWidth <= el.clientWidth)")
    loc("#memberSearch").fill("ADMIN")
    expect(loc(".member-order-btn")).to_have_count(0)
    expect(loc("#memberList")).to_contain_text("admin")
    loc("#memberSearchClear").click()
    loc(".member-order-btn:not(:disabled)").first.focus()
    expect(loc("#controlTip")).to_be_visible()
    page.keyboard.press("Escape")
    expect(loc("#controlTip")).to_have_count(0)

    loc(".member-edit-btn").first.click()
    field = loc("#memberEditForm [name=title]")
    expect(field).to_be_focused()
    field.fill("测试岗位")
    member_id = loc("#memberEditForm").get_attribute("data-member-id")
    page.route(f"**/api/members/{member_id}", lambda route: route.fulfill(
        status=409, json={"error": "测试保存冲突"}), times=1)
    save = loc("#memberEditForm [type=submit]")
    save.click()
    expect(loc("#memberEditForm [role=alert]")).to_contain_text("测试保存冲突")
    expect(field).to_have_value("测试岗位")
    save.click()
    expect(loc("#memberEditModal")).to_be_hidden()
    expect(loc("#memberList")).to_contain_text("测试岗位")

    visit("system")
    loc('[data-system-section="backupTitle"]').click()
    loc("#manualBackupForm button").click()
    expect(loc("#backupSummary")).to_contain_text("最近一份已校验备份")
    restore = loc(".backup-restore-btn").first
    restore.click()
    expect(loc("dialog.ui-modal .secondary")).to_be_focused()
    page.keyboard.press("Escape")
    expect(restore).to_be_focused()
    assert not any(path.endswith("/backups/restore") for path in writes)

    visit("releases")
    loc("#releases [data-annual]").click()
    date = loc("#releases [data-cal-day]").first
    date.click()
    loc(".rl-mark [name=label]").fill("确认测试")
    loc(".rl-mark [type=submit]").click()
    expect(loc(".rl-mark")).to_be_hidden()
    date.click()
    button = loc(".rl-day-entry").filter(has_text="确认测试").locator("[data-delete-mark]")
    button.click()
    expect(loc(".ui-popconfirm")).to_be_in_viewport(ratio=1)
    page.keyboard.press("Escape")
    expect(button).to_be_focused()
    button.click()
    with page.expect_response(lambda r: r.request.method == "DELETE" and r.url.endswith("/milestone")) as deleted:
        loc(".ui-popconfirm .danger").click()
    assert deleted.value.ok
    expect(loc(".ui-popconfirm")).to_have_count(0)
    assert not errors, errors


def main():
    with tempfile.TemporaryDirectory(prefix="team-loop-ui-") as folder:
        os.environ.update(TEAM_LOOP_DATA_DIR=folder, TEAM_LOOP_DB_PATH=str(Path(folder) / "test.db"),
                          TEAM_LOOP_BACKUP_DIR=str(Path(folder) / "backups"), TEAM_LOOP_ENV="gray",
                          TEAM_LOOP_REQUIRE_HTTPS="0")
        subprocess.run([BINARY, "--migrate-only"], cwd=ROOT, check=True)
        server = RustServer(("127.0.0.1", 0), None)
        try:
            with sync_playwright() as p:
                chrome = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium")
                browser = p.chromium.launch(executable_path=chrome)
                try:
                    exercise(browser.new_page(locale="zh-CN"), f"http://127.0.0.1:{server.server_port}")
                finally:
                    browser.close()
        finally:
            server.server_close()
    print("PASS desktop widths, directory search, tooltip, drawer retry, backup cancel and calendar confirmation")


if __name__ == "__main__":
    main()
