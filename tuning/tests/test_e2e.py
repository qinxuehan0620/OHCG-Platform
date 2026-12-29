"""浏览器端到端验证（Playwright + 本机 Chrome/Edge，标记 e2e）。

测试自行启动一个临时 Flask/Werkzeug 服务与临时数据目录，不依赖外部已启动服务。
若本机没有 Playwright 或浏览器，则自动跳过；不影响其余 pytest 用例。
"""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest

from ohcg.web import create_app

pytestmark = pytest.mark.e2e

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def _find_chrome() -> str | None:
    for path in CHROME_CANDIDATES:
        if Path(path).exists():
            return path
    return None


@pytest.fixture(scope="module")
def live_server(tmp_path_factory):
    from werkzeug.serving import make_server

    data_dir = tmp_path_factory.mktemp("e2e-data")
    app = create_app(data_dir=data_dir, auto_bootstrap=True, testing=True)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        yield base
    finally:
        server.shutdown()
        thread.join(timeout=5)


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright 未安装")
    chrome = _find_chrome()
    if not chrome:
        pytest.skip("未找到本机 Chrome/Edge")
    with sync_api.sync_playwright() as p:
        launched = p.chromium.launch(executable_path=chrome, headless=True, args=["--no-sandbox", "--disable-gpu"])
        yield launched
        launched.close()


def _post(base: str, path: str, payload: dict) -> dict:
    req = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def _new_page(browser, base: str, hash_part: str = "", requests: list[str] | None = None):
    # Playwright 的 wait_for_function/evaluate 需要 eval；测试上下文显式绕过 CSP，
    # 应用本身仍返回严格 CSP（由 test_page_loads_under_strict_csp_without_bypass 单独验证）。
    context = browser.new_context(viewport={"width": 1440, "height": 960}, locale="zh-CN", bypass_csp=True)
    page = context.new_page()
    errors: list[str] = []
    console_errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    if requests is not None:
        page.on("request", lambda req: requests.append(req.url))
    page.goto(base + ("/" + hash_part if hash_part else ""), wait_until="networkidle", timeout=30000)
    page.wait_for_function("document.querySelector('#topbarMission') && document.querySelector('#topbarMission').innerText.includes('工程')", timeout=15000)
    page.wait_for_timeout(400)
    return page, errors, console_errors


def test_workbench_full_loop_in_real_browser(browser, live_server):
    _post(live_server, "/api/reset", {"mode": "ready"})
    requests: list[str] = []
    page, errors, console_errors = _new_page(browser, live_server, requests=requests)
    def generated_tree_requests() -> list[str]:
        return [url for url in requests if url.endswith("/generated")]

    try:
        assert "基准未通过 A-03" in page.locator(".verdict-card").inner_text()
        assert page.locator(".advice-card").count() == 4
        assert page.locator("#btnApplyAdvice").is_enabled()
        assert "28.00" not in page.locator(".metrics-title").inner_text()
        # 优化回归：初始化只拉取一次生成树（此前 init 会重复触发一次）。
        assert len(generated_tree_requests()) == 1

        page.locator("#btnApplyAdvice").click()
        page.wait_for_function("document.querySelector('#advicePanel .result-note') !== null", timeout=20000)
        page.wait_for_timeout(900)
        assert "A-03 调优通过" in page.locator(".verdict-card").inner_text()
        assert "已调优" in page.locator("#topbarMission").inner_text()
        assert "v1.1.0" in page.locator("#topbarMission").inner_text()
        assert page.locator(".advice-card.is-applied").count() == 4
        assert page.locator(".advice-card.is-skipped").count() == 0
        page.wait_for_selector(".tree-row--file", timeout=10000)
        assert len(generated_tree_requests()) == 2  # 初始 1 次 + 回写后新版本 1 次
        metrics_text = page.locator("#metricsPanel").inner_text()
        assert "30.00" in metrics_text and "8.64" in metrics_text and "0.29" in metrics_text
        assert page.locator(".export-row a").count() >= 3
        assert page.locator('.export-row a[href*="format=md"]').count() == 1
        assert page.locator(".export-row a", has_text="导出工程 zip").count() == 1

        # 生成工程树 → 文件预览抽屉
        assert "WidgetCard.ets" in page.locator("#genPanel").inner_text()
        page.locator(".tree-row--file", has_text="WidgetCard.ets").first.click()
        page.wait_for_selector(".file-drawer", timeout=10000)
        assert page.locator(".file-drawer h2").inner_text() == "WidgetCard.ets"
        code = page.locator(".file-drawer .code-view").inner_text()
        assert "struct WidgetCard" in code and "BUS_CURRENT" in code
        page.locator('.file-drawer [data-action="close-drawer"]').last.click()
        page.wait_for_timeout(300)
        assert page.locator("#drawerRoot").get_attribute("hidden") is not None

        # 终端预览三卡 + 场景切换
        page.locator("#tab-preview").click()
        page.wait_for_timeout(500)
        assert page.locator(".preview-device").count() == 3
        assert page.locator(".term-comp").count() == 9
        assert "示意数据" in page.locator("#previewTop").inner_text()
        page.locator('[data-preview-scenario="overlimit"]').click()
        page.wait_for_timeout(500)
        assert "持续越限" in page.locator("#previewTop .seg-item.is-active").inner_text()
        assert "51.4" in page.locator("#previewCards").inner_text()
        assert errors == []
        assert console_errors == []
    finally:
        page.context.close()


def test_page_loads_under_strict_csp_without_bypass(browser, live_server):
    """不绕过 CSP 的真实页面：外部 app.js 必须能启动并渲染，且没有 CSP/JS 错误。"""

    _post(live_server, "/api/reset", {"mode": "ready"})
    context = browser.new_context(viewport={"width": 1440, "height": 960}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    console_errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    try:
        page.goto(live_server + "/", wait_until="networkidle", timeout=30000)
        page.wait_for_selector("#topbarMission .mission-chip", timeout=15000)
        page.wait_for_selector(".advice-card", timeout=15000)
        assert "基准未通过 A-03" in page.locator(".verdict-card").inner_text()
        assert page.locator("#bootScreen").get_attribute("hidden") is not None
        assert errors == []
        assert console_errors == []
    finally:
        context.close()


def test_assembly_ui_edit_conflict_and_palette(browser, live_server):
    _post(live_server, "/api/reset", {"mode": "ready"})
    page, errors, console_errors = _new_page(browser, live_server, "#assembly")
    try:
        page.wait_for_timeout(400)
        # 对已生成的 current-trend 做编辑：自动另存 1.1.0 草稿并清除活动报告
        assert page.locator("#canvasPanel .canvas-head h2").inner_text() == "电源电流趋势"
        assert page.locator(".canvas-component").count() == 2
        assert page.locator(".canvas-component.is-selected").count() == 1
        title_input = page.locator('[data-inspector-field="props.title"]')
        title_input.fill("母线电流实时趋势")
        title_input.press("Enter")
        page.wait_for_function("document.querySelector('#topbarMission').innerText.includes('v1.1.0')", timeout=15000)
        page.wait_for_timeout(700)
        assert "草稿" in page.locator("#topbarMission").inner_text()
        assert "尚无基准报告" in page.locator("#topbarMission").inner_text()
        assert page.locator(".canvas-component .cv-title").first.inner_text() == "母线电流实时趋势"

        # 切到草稿态的 power-monitor 继续测试四组件画布
        page.locator('#cardSwitcher [data-card-id="power-monitor"]').click()
        page.wait_for_timeout(900)
        assert page.locator("#canvasPanel .canvas-head h2").inner_text() == "母线电源监测"
        assert page.locator(".canvas-component").count() == 4
        assert page.locator(".canvas-component.is-selected").count() == 1
        assert page.locator('[data-inspector-field="binding.param"]').count() == 1
        assert "草稿" in page.locator("#topbarMission").inner_text()

        # 拖拽组件：沿 X 方向移动并保存
        comp = page.locator('.canvas-component[data-component-id="comp-voltage"]')
        box = comp.bounding_box()
        assert box is not None
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] / 2 + 16, box["y"] + box["height"] / 2, steps=8)
        page.mouse.up()
        page.wait_for_timeout(900)
        moved = page.locator('.canvas-component[data-component-id="comp-voltage"]')
        assert float(moved.get_attribute("data-x")) > 4.5
        assert page.locator(".issue-item--error").count() == 0

        # 造成重叠：即时校验红框 + LAYOUT_OVERLAP
        page.locator('.canvas-component[data-component-id="comp-attitude"]').click()
        page.wait_for_timeout(400)
        y_input = page.locator('[data-inspector-field="y"]')
        y_input.fill("4")
        y_input.press("Enter")
        page.wait_for_function("document.querySelectorAll('.canvas-component.has-error').length >= 2", timeout=15000)
        page.wait_for_timeout(500)
        assert "LAYOUT_OVERLAP" in page.locator(".issue-list").inner_text()
        assert "阻断问题" in page.locator(".validation-head").inner_text()

        # 修正错误 → 清理，再测试组件库点击添加
        y_input2 = page.locator('[data-inspector-field="y"]')
        y_input2.fill("50")
        y_input2.press("Enter")
        page.wait_for_function("document.querySelectorAll('.canvas-component.has-error').length === 0", timeout=15000)
        page.wait_for_timeout(400)
        page.locator('.canvas-component[data-component-id="comp-alarm-bar"]').click()
        page.wait_for_timeout(400)
        page.locator('#canvasPanel .tool-btn[data-action="delete-component"]').click()
        page.wait_for_timeout(900)
        assert page.locator(".canvas-component").count() == 3
        assert "已删除组件" in page.locator("#toastRoot").inner_text()

        page.locator('.palette-item[data-component-type="telemetry_value"]').click()
        page.wait_for_timeout(1000)
        assert page.locator(".canvas-component").count() == 4
        assert "已添加「数值面板」" in page.locator("#toastRoot").inner_text()
        assert page.locator(".canvas-component.is-selected").count() == 1
        new_comp = page.locator(".canvas-component.is-selected")
        assert new_comp.get_attribute("data-component-id") == "comp-telemetry-value-1"

        # 参数绑定下拉：自动带入字典默认单位 / 量程 / 小数位
        page.locator('[data-inspector-field="binding.param"]').select_option("BUS_VOLTAGE")
        page.wait_for_timeout(900)
        assert page.locator('[data-inspector-field="binding.unit"]').input_value() == "V"
        assert page.locator('[data-inspector-field="binding.range_max"]').input_value() == "32"
        assert "母线电压" in page.locator(".param-card").inner_text()
        assert errors == []
        assert console_errors == []
    finally:
        page.context.close()
