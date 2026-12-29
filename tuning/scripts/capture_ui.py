"""用本机 Chrome + Playwright 走查三视图并生成交付截图。

前提：
1. 已安装 requirements-dev.txt 中的 playwright；
2. 本机存在 Chrome（默认自动探测常见路径，也可 --chrome 指定）；
3. 已启动 OHCG Web 原型（默认 http://127.0.0.1:5000）。

运行：
    .venv\\Scripts\\python.exe scripts/capture_ui.py
"""
from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS = ROOT / "artifacts"

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def find_chrome(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    for path in CHROME_CANDIDATES:
        if Path(path).exists():
            return path
    raise SystemExit("未找到 Chrome/Edge，可用 --chrome 指定可执行文件路径。")


def wait_no_toast(page) -> None:
    """等待自动消失的成功/信息 toast 不再遮挡顶栏。"""
    for _ in range(70):
        if page.locator("#toastRoot .toast").count() == 0:
            return
        page.wait_for_timeout(100)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:5000")
    parser.add_argument("--chrome", default=None)
    args = parser.parse_args()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise SystemExit("缺少 playwright，请执行：.venv\\Scripts\\python.exe -m pip install -r requirements-dev.txt") from exc

    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    chrome = find_chrome(args.chrome)
    console_errors: list[str] = []
    page_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chrome, headless=True, args=["--no-sandbox", "--disable-gpu"])
        # 截图脚本会使用 page.evaluate 触发重置；仅测试上下文绕过 CSP，应用响应头仍为严格 CSP。
        context = browser.new_context(
            viewport={"width": 1440, "height": 960}, device_scale_factor=1, locale="zh-CN", bypass_csp=True
        )
        page = context.new_page()
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        page.goto(args.base_url, wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(700)
        # 1) 重置为就绪态（基准 awaiting_writeback）并截基准工作台
        page.evaluate(
            "fetch('/api/reset', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({mode:'ready'})}).then(r=>r.json())"
        )
        page.reload(wait_until="networkidle")
        page.wait_for_timeout(900)
        assert page.locator("#btnApplyAdvice").count() == 1
        assert "基准未通过 A-03" in page.locator(".verdict-card").inner_text()
        page.screenshot(path=str(ARTIFACTS / "ui-workbench-baseline.png"))
        print("[1/6] ui-workbench-baseline.png")

        # 2) 全选（默认已全选）→ 应用 → completed，截最终调优工作台
        page.locator("#btnApplyAdvice").click()
        page.wait_for_function("document.querySelector('#advicePanel .result-note') !== null", timeout=20000)
        page.wait_for_timeout(900)
        wait_no_toast(page)
        assert "A-03 调优通过" in page.locator(".verdict-card").inner_text()
        assert "A-03 调优通过" in page.locator("#advicePanel .result-note").inner_text()
        page.screenshot(path=str(ARTIFACTS / "ui-workbench.png"))
        print("[2/6] ui-workbench.png（completed / A-03 通过）")

        # 3) 打开生成源码抽屉
        page.locator(".tree-row--file", has_text="WidgetCard.ets").first.click()
        page.wait_for_selector(".file-drawer", timeout=10000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(ARTIFACTS / "ui-file-drawer.png"))
        page.locator('.file-drawer [data-action="close-drawer"]').last.click()
        page.wait_for_timeout(300)
        print("[3/6] ui-file-drawer.png")

        # 4) 重置 ready → 装配画布切换“母线电源监测”截图（草稿四组件）
        page.evaluate(
            "fetch('/api/reset', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({mode:'ready'})}).then(r=>r.json())"
        )
        page.reload(wait_until="networkidle")
        page.wait_for_timeout(700)
        page.locator("#tab-assembly").click()
        page.wait_for_timeout(500)
        page.locator('#cardSwitcher [data-card-id="power-monitor"]').click()
        page.wait_for_timeout(1000)
        assert page.locator(".canvas-component").count() == 4
        assert page.locator(".canvas-component.is-selected").count() == 1
        assert page.locator("[data-inspector-field]").count() > 10
        page.screenshot(path=str(ARTIFACTS / "ui-assembly.png"))
        print("[4/6] ui-assembly.png")

        # 5) 触发重叠冲突，截即时校验与红框
        page.locator('.canvas-component[data-component-id="comp-attitude"]').click()
        page.wait_for_timeout(400)
        y_input = page.locator('[data-inspector-field="y"]')
        y_input.fill("4")
        y_input.press("Enter")
        page.wait_for_function("document.querySelectorAll('.canvas-component.has-error').length >= 2", timeout=15000)
        page.wait_for_timeout(500)
        assert "LAYOUT_OVERLAP" in page.locator(".issue-list").inner_text()
        page.screenshot(path=str(ARTIFACTS / "ui-assembly-conflict.png"))
        print("[5/6] ui-assembly-conflict.png")

        # 6) 重置 ready → 终端预览（持续越限，展示告警色）
        page.evaluate(
            "fetch('/api/reset', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({mode:'ready'})}).then(r=>r.json())"
        )
        page.reload(wait_until="networkidle")
        page.wait_for_timeout(700)
        page.locator("#tab-preview").click()
        page.wait_for_timeout(500)
        page.locator('[data-preview-scenario="overlimit"]').click()
        page.wait_for_timeout(700)
        assert page.locator(".preview-device").count() == 3
        assert page.locator(".term-comp").count() == 9
        assert "示意数据" in page.locator("#previewTop").inner_text()
        page.screenshot(path=str(ARTIFACTS / "ui-preview.png"))
        print("[6/6] ui-preview.png")

        # 恢复默认视图 + 就绪态，供用户打开即见调优工作台基准
        page.locator("#tab-workbench").click()
        page.wait_for_timeout(300)
        page.evaluate(
            "fetch('/api/reset', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({mode:'ready'})}).then(r=>r.json())"
        )
        page.reload(wait_until="networkidle")
        page.wait_for_timeout(700)

        browser.close()

    if page_errors:
        raise SystemExit(f"页面存在 JS 异常：{page_errors}")
    if console_errors:
        raise SystemExit(f"浏览器 console 存在 error：{console_errors}")
    print("截图完成；页面无 JS 异常、无 console error。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
