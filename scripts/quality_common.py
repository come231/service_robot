"""Shared public contracts for the local quality gate (standard library only)."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(path.suffix + ".tmp")
    pending.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pending.replace(path)


def run_command(command, *, cwd, log_path, env=None, timeout=600):
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log:
        try:
            result = subprocess.run(command, cwd=cwd, env=env, stdout=log,
                                    stderr=subprocess.STDOUT, timeout=timeout,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"Command timed out; log: {log_path}") from exc
    if result.returncode:
        raise RuntimeError(f"Command exited {result.returncode}; log: {log_path}")


def source_fingerprint(root=ROOT):
    """Include staged content, unstaged content, new files, deletions and HEAD."""
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE)

    digest = hashlib.sha256()
    digest.update(git("rev-parse", "HEAD"))
    digest.update(git("diff", "--cached", "--binary", "--no-ext-diff"))
    names = git("ls-files", "--cached", "--others", "--exclude-standard", "-z")
    for name in sorted(set(names.split(b"\0")) - {b""}):
        digest.update(name + b"\0")
        path = root / os.fsdecode(name)
        if path.is_symlink():
            digest.update(b"SYMLINK:" + os.fsencode(os.readlink(path)))
        elif path.is_file():
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
        else:
            digest.update(b"MISSING")
        digest.update(b"\0")
    return digest.hexdigest()


def execute_pipeline(stages, report_path: Path, fingerprint):
    report = {"schema_version": 1, "started_at": utc_now(), "status": "running",
              "stages": [{"name": name, "status": "not_run"} for name, _ in stages]}
    write_json(report_path, report)  # Invalidate any previous success before running.
    try:
        if [name for name, _ in stages] != ["tests", "build", "service"]:
            raise RuntimeError("Exactly three ordered stages are required: tests, build, service")
        report["source_fingerprint"] = fingerprint()
        for item, (_, action) in zip(report["stages"], stages):
            if fingerprint() != report["source_fingerprint"]:
                raise RuntimeError("Inputs changed; rerun all three stages")
            item.update(status="running", started_at=utc_now())
            write_json(report_path, report)
            print(f"START {item['name']}", flush=True)
            try:
                item["result"] = action()
                if fingerprint() != report["source_fingerprint"]:
                    raise RuntimeError("Inputs changed during validation")
            except Exception:
                item.update(status="failed", finished_at=utc_now())
                raise
            item.update(status="passed", finished_at=utc_now())
            write_json(report_path, report)
        report["status"] = "passed"
    except (Exception, KeyboardInterrupt) as exc:
        for item in report["stages"]:
            if item["status"] == "running":
                item["status"] = "failed"
        report.update(status="failed", error=str(exc) or type(exc).__name__)
    report["finished_at"] = utc_now()
    write_json(report_path, report)
    return report["status"] == "passed"


def require_clean_junit(path):
    """A green pytest exit is insufficient if tests skipped or xfailed."""
    cases = ET.parse(path).getroot().findall(".//testcase")
    if not cases:
        raise RuntimeError("No tests were executed")
    blocked = []
    for case in cases:
        output = "".join(case.itertext()).lower()
        if any(case.find(tag) is not None for tag in ("skipped", "failure", "error")) or "xpass" in output:
            blocked.append(case.get("name", "unknown"))
    if blocked:
        raise RuntimeError(f"Required tests not fully passed ({len(blocked)}): {', '.join(blocked)}")
    return len(cases)
