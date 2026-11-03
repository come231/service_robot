"""Start two isolated processes and run the documented protocol acceptance.

Run from backend/: python scripts/verify_closed_loop.py
Only loopback connections and temporary fixture data are used.
"""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main():
    framework_port, adapter_port = free_port(), free_port()
    runtime_root = ROOT / ".runtime"
    runtime_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=runtime_root) as directory:
        directory = Path(directory)
        env = dict(os.environ)
        env.update(CS_AUTH_MODE="development", CS_ADAPTER_TOKEN="local-protocol-fixture",
                   CS_ADAPTER_PORT=str(adapter_port), CS_ADAPTER_DB=str(directory / "adapter.sqlite3"),
                   CS_MEMORY_DB=str(directory / "memory.sqlite3"), CS_WORKFLOW_DB=str(directory / "workflow.sqlite3"),
                   CS_CHECKPOINT_DB=str(directory / "checkpoint.sqlite3"),
                   CS_FIXTURE_INSPECT_URL=f"http://127.0.0.1:{adapter_port}/inspect",
                   CS_FIXTURE_CHANGE_URL=f"http://127.0.0.1:{adapter_port}/change",
                   CS_ACCEPTANCE_URL=f"http://127.0.0.1:{framework_port}")
        for key in ("CS_ADMIN_KEY", "CS_PLATFORM_KEY", "CS_KB_PATH", "CS_CAPABILITIES"):
            env.pop(key, None)
        processes = []
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with (directory / "servers.log").open("w+", encoding="utf-8") as log:
            try:
                for command in ([sys.executable, "-m", "examples.reference_adapter"],
                                [sys.executable, "-m", "uvicorn", "examples.framework_app:create_app", "--factory",
                                 "--host", "127.0.0.1", "--port", str(framework_port)]):
                    processes.append(subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=log, creationflags=creationflags))
                deadline = time.monotonic() + 45
                with httpx.Client(timeout=1, trust_env=False) as client:
                    while time.monotonic() < deadline:
                        if any(p.poll() is not None for p in processes):
                            raise RuntimeError("Fixture server exited during startup")
                        try:
                            response = client.get(env["CS_ACCEPTANCE_URL"] + "/api/health")
                            if response.status_code == 200:
                                break
                        except httpx.HTTPError:
                            pass
                        time.sleep(0.2)
                    else:
                        raise RuntimeError("Framework startup timed out")
                accepted = subprocess.run(
                    [sys.executable, "-m", "examples.acceptance"], cwd=ROOT, env=env,
                    check=True, timeout=90, creationflags=creationflags,
                    capture_output=True, text=True, encoding="utf-8")
                print(accepted.stdout, end="")
            except Exception:
                log.flush()
                log.seek(0)
                print(log.read())
                raise
            finally:
                for process in processes:
                    process.terminate()
                for process in processes:
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()


if __name__ == "__main__":
    main()
