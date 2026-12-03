"""Start only this check's processes from the built ZIP and exercise real HTTP."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid
import zipfile

from quality_common import ROOT, run_command, write_json


def unpack_verified(archive, target):
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        if len(names) != len(set(names)):
            raise RuntimeError("Duplicate archive entries")
        manifest = json.loads(bundle.read("build-manifest.json"))
        expected = manifest["files"]
        if set(names) != set(expected) | {"build-manifest.json"}:
            raise RuntimeError("Archive manifest mismatch")
        for name, checksum in expected.items():
            path = target / name
            if not path.resolve().is_relative_to(target.resolve()):
                raise RuntimeError("Archive path escaped extraction directory")
            data = bundle.read(name)
            if hashlib.sha256(data).hexdigest() != checksum:
                raise RuntimeError(f"Archive checksum mismatch: {name}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    return manifest


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def fetch(url, body=None, *, timeout=5):
    request = Request(url, data=json.dumps(body).encode() if body is not None else None,
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=timeout) as response:
        data = response.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:
            raise RuntimeError("Unexpectedly large smoke response")
        return response.status, data, response.headers.get("Content-Type", "")


def sse(url, message, thread_id=None):
    status, raw, content_type = fetch(url, {"message": message, "thread_id": thread_id}, timeout=15)
    if status != 200 or "text/event-stream" not in content_type:
        raise RuntimeError("Expected SSE response")
    events = []
    event = "message"
    for line in raw.decode("utf-8").splitlines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            events.append((event, json.loads(line[5:].strip())))
    if not events or any(kind == "error" for kind, _ in events):
        raise RuntimeError("Empty or failed SSE stream")
    return events


def run(root=ROOT, output=None, archive=None):
    output = Path(output or root / ".quality/service").resolve()
    output.mkdir(parents=True, exist_ok=True)
    (output / "result.json").unlink(missing_ok=True)
    archive = Path(archive or root / ".quality/build/application.zip").resolve()
    if not archive.is_file():
        raise RuntimeError("Build artifact is missing; run build_project.py first")
    nonce = uuid.uuid4().hex
    checks = []
    with tempfile.TemporaryDirectory(prefix="cs-built-smoke-") as isolated, ExitStack() as handles:
        temp = Path(isolated)
        package = temp / "package"
        package.mkdir()
        manifest = unpack_verified(archive, package)
        runtime = temp / "runtime"
        runtime.mkdir()
        env = dict(os.environ, PYTHONUTF8="1", QUALITY_NONCE=nonce,
                   PYTHONPATH=os.pathsep.join([str(package / "backend/src"), str(package / "scripts")]))
        env.pop("QUALITY_EMPTY_KB", None)
        processes = []

        run_probe = '''
from cs_framework.domain.runs import RunScope, RunRequest
from cs_framework.persistence.run_store import SqliteRunStore
scope = RunScope('smoke', 'assistant', 'user', 'conversation')
store = SqliteRunStore('runtime.sqlite3')
run, created = store.create(scope, RunRequest('hello', 'builtin'), 'smoke-key')
if not created:
    raise RuntimeError('Fresh smoke run was not created')
running = store.transition(scope, run.id, 'running', expected_version=1)
done = store.transition(scope, run.id, 'succeeded', expected_version=running.version)
reopened = SqliteRunStore('runtime.sqlite3')
if reopened.get(scope, run.id) != done:
    raise RuntimeError('Run snapshot did not survive reopen')
if [event.seq for event in reopened.events(scope, run.id)] != [1, 2, 3]:
    raise RuntimeError('Run event replay is incomplete')
import asyncio
from cs_framework.runtimes.contracts import RuntimeInvocation, stream_runtime
from cs_framework.runtimes.mock import MockRuntime
async def check_runtime():
    task = RuntimeInvocation('mock-smoke', scope, RunRequest('hello', 'mock'))
    events = [event async for event in stream_runtime(MockRuntime(('a', 'b')), task)]
    if [event.event_type for event in events] != ['message.delta', 'message.delta', 'message.completed', 'run.succeeded']:
        raise RuntimeError('Packaged mock runtime event contract failed')
    if events[-2].payload != {'text': 'ab'}:
        raise RuntimeError('Packaged mock runtime text completion failed')
asyncio.run(check_runtime())
'''
        run_command([sys.executable, '-c', run_probe], cwd=runtime, env=env,
                    log_path=output / 'run-storage.log', timeout=30)
        checks.append('run-event-persistence')
        checks.append('mock-runtime-contract')

        def launch(command, label, environment=env):
            log = handles.enter_context((output / f"{label}.log").open("w", encoding="utf-8"))
            process = subprocess.Popen(command, cwd=runtime, env=environment, stdout=log, stderr=log,
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            processes.append(process)
            return process

        def wait_ready(process, url, validate):
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("Own service process exited before readiness; inspect logs")
                try:
                    _, data, _ = fetch(url, timeout=1)
                    if validate(data):
                        time.sleep(0.1)
                        if process.poll() is not None:
                            raise RuntimeError("Own process did not retain its listener")
                        return
                except (URLError, TimeoutError, ConnectionError):
                    pass
                time.sleep(0.15)
            raise RuntimeError("Service readiness timed out")

        def backend(label, environment):
            port = free_port()
            base = f"http://127.0.0.1:{port}"
            process = launch([sys.executable, "-m", "uvicorn", "smoke_app:create_app", "--factory",
                              "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"], label, environment)
            wait_ready(process, base + "/__quality__/ready", lambda data: json.loads(data).get("nonce") == nonce)
            return base

        try:
            base = backend("backend", env)
            health = json.loads(fetch(base + "/api/health")[1])
            stats = json.loads(fetch(base + "/api/store/stats")[1])
            if health.get("ok") is not True or not stats.get("count") or stats.get("last_index_error"):
                raise RuntimeError("Backend is alive but knowledge is not ready")
            answered = sse(base + "/api/chat", "客服几点上班？")
            if not any(kind == "token" and data.get("text") for kind, data in answered):
                raise RuntimeError("No answer text")
            if answered[-1][0] != "done" or answered[-1][1].get("stage") != "answered" or not answered[-1][1].get("citations"):
                raise RuntimeError("Answer did not finish with citations")
            checks += ["backend-health", "indexed-knowledge", "sse-answer-citations"]
            handoff = sse(base + "/api/chat", "我要转人工")
            handoff_id = handoff[-1][1]["thread_id"]
            if handoff[-1][1].get("stage") != "handoff":
                raise RuntimeError("Handoff did not interrupt")
            resumed = json.loads(fetch(base + "/api/handoff/resume", {"thread_id": handoff_id, "reply": "人工冒烟回复"})[1])
            if resumed.get("ok") is not True or resumed.get("phase") != "done":
                raise RuntimeError("Handoff did not resume")
            try:
                fetch(base + "/api/chat", {"message": " "})
                raise RuntimeError("Blank message was accepted")
            except HTTPError as exc:
                if exc.code != 400:
                    raise
            checks += ["handoff-resume", "blank-message-rejected"]
            empty = backend("empty-backend", dict(env, QUALITY_EMPTY_KB="1"))
            refused = sse(empty + "/api/chat", "客服几点上班？")
            if not any(kind == "refusal" and data.get("reason") == "no_hit" for kind, data in refused) or refused[-1][1].get("stage") != "refused":
                raise RuntimeError("Empty knowledge did not refuse")
            checks.append("empty-kb-refusal")
            port = free_port()
            static = launch([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1",
                             "--directory", str(package / "frontend")], "frontend")
            front = f"http://127.0.0.1:{port}"
            expected_js = manifest["files"]["frontend/dist/ai-cs-bot.js"]
            wait_ready(static, front + "/dist/ai-cs-bot.js", lambda data: hashlib.sha256(data).hexdigest() == expected_js)
            if b"ai-cs-bot" not in fetch(front + "/demo/plain.html")[1]:
                raise RuntimeError("Demo page is missing the assistant")
            if any(process.poll() is not None for process in processes):
                raise RuntimeError("A service exited during smoke checks")
            checks.append("built-frontend-http")
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
    result = {"status": "passed", "profile": "offline-smoke", "checks": checks,
              "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(), "owned_processes_cleaned": True}
    write_json(output / "result.json", result)
    return result


if __name__ == "__main__":
    try:
        print(run())
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
