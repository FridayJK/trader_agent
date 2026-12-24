"""真实浏览器回归：删除必须由页面内确认框启动，并最终改变服务端自选池。

测试用独立端口 + SQLite 临时副本，不读写 data/equity.db，也不调用外部行情接口。
需要先安装 requirements-dev.txt，并执行 ``playwright install chromium``。
"""
from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests


pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect, sync_playwright  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.browser


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _copy_db(target: Path) -> None:
    source = sqlite3.connect(ROOT / "data" / "equity.db")
    try:
        dest = sqlite3.connect(target)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()


@pytest.fixture(scope="module")
def isolated_server(tmp_path_factory):
    """启动与开发服务同代码、但使用临时 DB 和临时技能卡目录的 Uvicorn。"""
    data_dir = tmp_path_factory.mktemp("meridian-ui")
    db_path = data_dir / "equity.db"
    _copy_db(db_path)
    port = _free_port()
    log_path = data_dir / "server.log"
    env = os.environ.copy()
    env.update({
        "MERIDIAN_DB_PATH": str(db_path),
        "MERIDIAN_SKILL_CARD_DIR": str(data_dir / "skill_cards"),
        "PYTHONUNBUFFERED": "1",
    })
    with log_path.open("w") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
        )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    while time.time() < deadline:
        if proc.poll() is not None:
            pytest.fail("隔离测试服务启动失败：\n" + log_path.read_text(errors="replace")[-3000:])
        try:
            if requests.get(base_url + "/api/meta", timeout=1).status_code == 200:
                break
        except requests.RequestException:
            pass
        time.sleep(0.2)
    else:
        proc.terminate()
        pytest.fail("隔离测试服务启动超时：\n" + log_path.read_text(errors="replace")[-3000:])
    try:
        yield {"base_url": base_url, "db_path": db_path, "log_path": log_path}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        launched = pw.chromium.launch(headless=True)
        yield launched
        launched.close()


def test_delete_uses_in_page_confirmation_and_removes_stock(isolated_server, browser):
    base_url = isolated_server["base_url"]
    meta = requests.get(base_url + "/api/meta", timeout=10).json()
    assert meta["active_job"] is None
    before = meta["stocks"]
    target = meta["universe"][0]
    code, name = target["code"], target["name"]

    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    native_dialogs = []
    page.on("dialog", lambda dialog: (native_dialogs.append(dialog.message), dialog.dismiss()))
    delete_requests = []
    page.on("request", lambda req: delete_requests.append(req.url) if req.method == "DELETE" else None)

    page.goto(f"{base_url}/#/stock/{code}", wait_until="networkidle")
    page.locator("[data-delete-stock]").wait_for(state="visible")
    page.locator("[data-delete-stock]").click()

    # 关键回归：不再调用会被内嵌预览 / 浏览器静默拦截的 window.confirm。
    confirm = page.locator("#wl-delete-backdrop")
    expect(confirm).to_be_visible()
    expect(page.locator(".modal-title")).to_contain_text("删除这只股票")
    expect(confirm).to_contain_text(name)
    expect(confirm).to_contain_text(code)
    assert native_dialogs == []
    assert delete_requests == []

    # 取消不能产生任何删除请求，页面仍在个股研判。
    page.locator("#wl-delete-cancel").click()
    expect(confirm).to_have_count(0)
    page.wait_for_timeout(250)
    assert delete_requests == []
    assert page.url.endswith(f"/#/stock/{code}")

    # 确认后必须真正发出 DELETE、展示后台任务进度，并在完成回到总览。
    page.locator("[data-delete-stock]").click()
    expect(confirm).to_be_visible()
    with page.expect_request(lambda req: req.method == "DELETE" and code in req.url) as req_info:
        page.locator("#wl-delete-confirm").click()
    assert req_info.value.response().status == 200
    expect(page.locator("#mdw-job-overlay")).to_be_visible()
    expect(page.locator("#job-title")).to_contain_text("正在删除并重算")
    page.wait_for_url(re.compile(r"/#/overview$"), timeout=180_000)
    page.locator(".page-title").wait_for(state="visible", timeout=30_000)
    assert native_dialogs == []

    # 验证结果不只在界面上：服务端的自选池和个股接口都已经改变。
    after = requests.get(base_url + "/api/meta", timeout=10).json()
    assert after["active_job"] is None
    assert after["stocks"] == before - 1
    assert all(item["code"] != code for item in after["universe"])
    assert requests.get(f"{base_url}/api/stocks/{code}", timeout=10).status_code == 404

    page.close()


def test_refresh_modal_controls_single_stock_and_all(isolated_server, browser):
    """The page must offer both scopes and send the chosen scope to /api/refresh.

    Server callbacks are intercepted in the browser, so this UI test never
    downloads market data and never changes the temporary database.
    """
    base_url = isolated_server["base_url"]
    meta = requests.get(base_url + "/api/meta", timeout=10).json()
    target = next(item for item in meta["universe"] if item["code"] != "600519")
    code, name = target["code"], target["name"]
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    native_dialogs = []
    page.on("dialog", lambda dialog: (native_dialogs.append(dialog.message), dialog.dismiss()))
    posted = []
    jobs = {}

    def handle_refresh(route):
        body = json.loads(route.request.post_data or "{}")
        posted.append(body)
        job_id = f"job_refresh_{body.get('scope')}_ui"
        jobs[job_id] = body
        route.fulfill(status=202, content_type="application/json", body=json.dumps({
            "job_id": job_id, "status": "running", "scope": body.get("scope"), "code": body.get("code"),
        }))

    def handle_job(route):
        job_id = route.request.url.rsplit("/", 1)[-1]
        body = jobs.get(job_id, {"scope": "stock", "code": code})
        is_stock = body.get("scope") == "stock"
        route.fulfill(status=200, content_type="application/json", body=json.dumps({
            "id": job_id, "kind": "refresh_stock" if is_stock else "refresh_all",
            "status": "done", "error": None,
            "result": {
                "scope": body.get("scope"), "code": code if is_stock else None,
                "name": name if is_stock else None,
                "message": "已刷新研判" if is_stock else "已刷新全部研判",
            },
            "progress": [{"time": "2026-12-24T11:30:00+08:00", "message": "正在刷新…"}],
        }))

    page.route("**/api/refresh", handle_refresh)
    page.route(re.compile(r".*/api/jobs/job_refresh_(?:stock|all)_ui$"), handle_job)

    page.goto(base_url + "/#/overview", wait_until="networkidle")
    page.locator("[data-refresh-open]").first.click()
    modal = page.locator("#wl-refresh-backdrop")
    expect(modal).to_be_visible()
    expect(modal).to_contain_text("刷新研判")
    expect(modal).to_contain_text(f"全部标的（{len(meta['universe'])} 只）")
    expect(modal.locator("#wl-refresh-all")).to_be_checked()

    # 先选“指定个股”，并确认请求里带着这只股票的代码。
    modal.locator("#wl-refresh-stock-scope").check()
    expect(modal.locator("#wl-refresh-stock")).to_be_enabled()
    modal.locator("#wl-refresh-stock").select_option(code)
    with page.expect_navigation(timeout=30_000):
        modal.locator("#wl-refresh-confirm").click()
    page.locator(".stock-head h1").wait_for(state="visible", timeout=30_000)
    assert page.url.endswith(f"/#/stock/{code}")
    assert posted[-1] == {"scope": "stock", "code": code}
    assert native_dialogs == []

    # 回到总览，默认应选“全部标的”；确认请求只带 scope=all。
    page.goto(base_url + "/#/overview", wait_until="networkidle")
    page.locator("[data-refresh-open]").first.click()
    modal = page.locator("#wl-refresh-backdrop")
    expect(modal).to_be_visible()
    expect(modal.locator("#wl-refresh-all")).to_be_checked()
    assert modal.locator("#wl-refresh-stock").is_disabled()
    with page.expect_navigation(timeout=30_000):
        modal.locator("#wl-refresh-confirm").click()
    page.locator(".page-title").wait_for(state="visible", timeout=30_000)
    assert posted[-1] == {"scope": "all"}
    assert len(posted) == 2
    assert native_dialogs == []
    page.close()
