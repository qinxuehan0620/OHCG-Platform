#!/usr/bin/env python3
"""用本机 Chrome + Playwright 走查一体化编辑器的生成、分析和回写流程。

运行（在仓库根目录）：
  tuning\\.venv\\Scripts\\python.exe .\\test-data\\browser-smoke.py
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError as exc:  # pragma: no cover - 依赖环境的友好提示
    raise SystemExit("未安装 Playwright，请使用 tuning\\.venv 中的 Python 运行本脚本。") from exc


ROOT = Path(__file__).resolve().parents[1]
RESULT_DIR = ROOT / "test-data" / "results"
CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def find_browser() -> str:
    for candidate in CHROME_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    raise SystemExit("未找到本机 Chrome/Edge，无法执行浏览器走查。")


def wait_for_server(base: str) -> dict:
    for _ in range(100):
        try:
            with urllib.request.urlopen(base + "/api/integration/health", timeout=2) as response:
                health = json.loads(response.read().decode("utf-8"))
                if health.get("ok"):
                    return health
        except Exception:
            time.sleep(0.15)
    raise RuntimeError("集成服务未在预期时间内启动")


def main() -> None:
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    temp_dir = tempfile.mkdtemp(prefix="ohcg-browser-smoke-")
    env = os.environ.copy()
    env.update(
        {
            "OHCG_PORT": str(port),
            "OHCG_HOST": "127.0.0.1",
            "OHCG_DATA_DIR": temp_dir,
            "PYTHONUTF8": "1",
        }
    )
    server = subprocess.Popen(
        ["node", "server.js"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    summary: dict = {
        "ok": False,
        "consoleErrors": [],
        "pageErrors": [],
        "minorObservations": [],
    }

    try:
        health = wait_for_server(base)
        summary["health"] = {
            "ok": health.get("ok"),
            "tuningAvailable": health.get("tuning", {}).get("available"),
            "python": health.get("tuning", {}).get("python"),
        }
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=find_browser(),
                headless=True,
                args=["--no-sandbox", "--disable-gpu"],
            )
            context = browser.new_context(
                viewport={"width": 1440, "height": 1000},
                bypass_csp=True,
                locale="zh-CN",
            )
            page = context.new_page()
            page.on(
                "console",
                lambda message: summary["consoleErrors"].append(message.text)
                if message.type == "error"
                else None,
            )
            page.on("pageerror", lambda error: summary["pageErrors"].append(str(error)))

            page.goto(base + "/", wait_until="networkidle", timeout=30000)
            entry = page.locator("header #oi-topbtn")
            entry.wait_for(timeout=10000)
            summary["title"] = page.title()
            assert "OHCG" in summary["title"] and "编辑器" in summary["title"], summary["title"]
            summary["initialVersion"] = page.evaluate("() => window.__OHCG_EDITOR__.getVersion()")
            assert summary["initialVersion"] == "1.3.0", summary["initialVersion"]

            page.get_by_role("button", name="预览联调", exact=True).click()
            preview = page.locator(".editor.previewing")
            assert preview.locator(".preview-heading h1").inner_text() == "电源分系统"
            assert preview.locator(".preview-heading span").inner_text() == "2×4"
            assert preview.locator(".library, .canvasbar, .validation, .resize, .chosen, aside").count() == 0
            assert preview.locator(".preview-switch").count() == 0
            page.get_by_role("button", name="返回装配画布", exact=True).click()
            assert page.locator(".canvasbar input").is_visible()
            assert page.locator(".validation").is_visible()
            page.get_by_role("button", name="工程管理", exact=True).click()

            page.set_viewport_size({"width": 388, "height": 820})
            for tab in ("协议导入", "装配画布", "预览联调", "工程管理"):
                page.get_by_role("button", name=tab, exact=True).click()
                assert entry.count() == 1 and entry.is_visible()
                assert page.locator(".oi-launcher").count() == 0
                assert page.locator("#ohcg-integration").is_hidden()
                entry.click()
                page.locator(".oi-close").click()
                assert page.locator("#ohcg-integration").is_hidden()
            page.set_viewport_size({"width": 1440, "height": 1000})
            entry.click()
            page.wait_for_selector("#oi-generate", timeout=5000)
            summary["drawerOpened"] = page.locator("#oi-generate").is_visible()
            assert summary["drawerOpened"]

            page.locator("#oi-generate").click()
            page.wait_for_function(
                "() => document.querySelector('#oi-status')?.textContent === '生成完成' "
                "|| !!document.querySelector('.oi-error')",
                timeout=30000,
            )
            assert page.locator(".oi-error").count() == 0, page.locator(".oi-error").inner_text()
            summary["statusAfterGenerate"] = page.locator("#oi-status").inner_text()
            summary["generateReceived"] = "已生成 26 个文件" in page.locator("#oi-body").inner_text()
            assert summary["statusAfterGenerate"] == "生成完成", summary["statusAfterGenerate"]
            assert summary["generateReceived"]

            page.locator("#oi-analyze").click()
            page.wait_for_function(
                "() => document.querySelector('#oi-status')?.textContent === '分析完成' "
                "|| !!document.querySelector('.oi-error')",
                timeout=30000,
            )
            assert page.locator(".oi-error").count() == 0, page.locator(".oi-error").inner_text()
            summary["statusAfterAnalyze"] = page.locator("#oi-status").inner_text()
            summary["analyzeProducedAdvice"] = page.locator("#oi-apply").is_visible()
            assert summary["statusAfterAnalyze"] == "分析完成", summary["statusAfterAnalyze"]
            assert summary["analyzeProducedAdvice"]

            page.locator("#oi-apply").click()
            page.wait_for_function(
                "() => window.__OHCG_EDITOR__.getVersion() === '1.4.0' "
                "&& document.querySelector('#oi-status')?.textContent === '调优回写与工程再生成完成' "
                "|| !!document.querySelector('.oi-error')",
                timeout=30000,
            )
            assert page.locator(".oi-error").count() == 0, page.locator(".oi-error").inner_text()
            summary["statusAfterApply"] = page.locator("#oi-status").inner_text()
            summary["appliedVersion"] = page.evaluate("() => window.__OHCG_EDITOR__.getVersion()")
            body_text = page.locator("#oi-body").inner_text()
            summary["applyResultVisible"] = (
                "版本 v1.3.0 → v1.4.0" in body_text and "复测结果" in body_text
            )
            assert summary["statusAfterApply"] == "调优回写与工程再生成完成", summary["statusAfterApply"]
            assert summary["appliedVersion"] == "1.4.0", summary["appliedVersion"]
            assert summary["applyResultVisible"]

            # 使用临时文件名，避免覆盖同版本的已有报告。
            report_name = Path(temp_dir).name + ".json"
            report_file = ROOT / "artifacts" / "tuning-reports" / report_name
            def unique_report(route):
                body = route.request.post_data_json
                body["fileName"] = report_name
                route.continue_(post_data=json.dumps(body))
            page.route("**/api/integration/report", unique_report)
            try:
                with page.expect_download(timeout=10000) as download:
                    page.locator("#oi-report").click()
                report = json.loads(download.value.path().read_text(encoding="utf-8"))
                assert report["versionAfter"] == summary["appliedVersion"]
                summary["reportDownload"] = True
            finally:
                report_file.unlink(missing_ok=True)

            screenshot = RESULT_DIR / "custom-e2e-editor.png"
            page.screenshot(path=str(screenshot), full_page=True)
            summary["screenshot"] = str(screenshot.relative_to(ROOT))
            browser.close()

        assert not summary["consoleErrors"], summary["consoleErrors"]
        assert not summary["pageErrors"], summary["pageErrors"]
        summary["ok"] = True
    except Exception as exc:
        summary["error"] = f"{type(exc).__name__}: {exc}"
        try:
            page.screenshot(path=str(RESULT_DIR / "custom-e2e-editor-failure.png"), full_page=True)
            summary["pageTextTail"] = page.locator("body").inner_text()[-1500:]
        except Exception:
            pass
        raise
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server.kill()
        shutil.rmtree(temp_dir, ignore_errors=True)
        REPORT_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("browser-smoke: OK -> " + str(REPORT_PATH))


REPORT_PATH = RESULT_DIR / "custom-e2e-browser.json"


if __name__ == "__main__":
    main()
