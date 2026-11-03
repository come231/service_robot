"""Start an offline fixture server and run the administration console browser test."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main() -> int:
    port = free_port()
    env = dict(os.environ)
    env["CS_ADMIN_TEST_URL"] = f"http://127.0.0.1:{port}"
    env["CS_RUNTIME_SETTINGS"] = str(ROOT / ".runtime" / "admin-test-settings.json")
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "examples.framework_app:create_app", "--factory",
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=creationflags)
    try:
        deadline = time.monotonic() + 30
        with httpx.Client(timeout=1, trust_env=False) as client:
            while time.monotonic() < deadline:
                try:
                    if client.get(env["CS_ADMIN_TEST_URL"] + "/api/health").status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if server.poll() is not None:
                    raise RuntimeError("admin fixture server exited")
                time.sleep(.2)
            else:
                raise RuntimeError("admin fixture server startup timed out")
        checked = subprocess.run([sys.executable, "scripts/test_admin_ui.py"], cwd=ROOT,
                                 env=env, creationflags=creationflags,
                                 capture_output=True, text=True, encoding="utf-8")
        print(checked.stdout, end="")
        if checked.stderr:
            print(checked.stderr, file=sys.stderr, end="")
        return checked.returncode
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


if __name__ == "__main__":
    raise SystemExit(main())
