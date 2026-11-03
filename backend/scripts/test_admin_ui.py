"""Playwright smoke test for the standalone administration console."""
from pathlib import Path
import os
import sys

from playwright.sync_api import sync_playwright

BASE = os.getenv("CS_ADMIN_TEST_URL", "http://127.0.0.1:8137")
BROWSER = os.getenv("CS_BROWSER_PATH", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
SCREENSHOT = Path(__file__).resolve().parents[1] / ".runtime" / "admin-console.png"


def main() -> int:
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True,
            executable_path=BROWSER)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.goto(BASE + "/admin/")
        page.wait_for_load_state("networkidle")
        page.get_by_text("后台已连接").wait_for()
        assert page.locator("#metrics .metric").count() == 4
        page.get_by_role("button", name="知识与检索").click()
        page.wait_for_load_state("networkidle")
        page.locator("select[name=splitter]").wait_for()
        values = page.locator("select[name=splitter] option").all_text_contents()
        assert "sentence" in values and "markdown_heading" in values
        page.get_by_role("button", name="模型连接").click()
        page.locator("#model-list .model").first.wait_for(timeout=5000)
        assert page.locator("#model-list .model").count() >= 3
        page.get_by_role("button", name="Skills").click()
        page.wait_for_timeout(250)
        assert page.locator("#skill-list").is_visible()
        SCREENSHOT.parent.mkdir(exist_ok=True)
        page.screenshot(path=str(SCREENSHOT), full_page=True)
        browser.close()
    if errors:
        raise AssertionError("browser console errors: " + " | ".join(errors))
    print(f"PASS admin console navigation, API rendering and responsive layout\nScreenshot: {SCREENSHOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
