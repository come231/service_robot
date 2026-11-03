"""Run browser contract pages against the actual Web Component.

Requires optional `pip install playwright` and a Chromium browser. Use --browser
to select an installed executable, or install one with `playwright install chromium`.
"""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser")
    args = parser.parse_args()
    frontend = Path(__file__).resolve().parents[2] / "frontend"
    class QuietHandler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(frontend)))
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=args.browser)
            try:
                for name in ("test-parser", "test-launcher", "test-robot", "test-integration"):
                    page = browser.new_page()
                    page.goto(f"http://127.0.0.1:{server.server_port}/demo/{name}.html")
                    page.wait_for_function("window.__RESULT__ !== undefined", timeout=60000)
                    result = page.evaluate("window.__RESULT__")
                    print(json.dumps({"page": name, **result}, ensure_ascii=False))
                    assert result["fail"] == 0, name
                    page.close()
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


if __name__ == "__main__":
    main()
