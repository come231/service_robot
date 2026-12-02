"""Run a single CI stage while enforcing the three-stage artifact contract."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import build_project
from quality_common import ROOT, source_fingerprint, utc_now, write_json
import smoke_service
import test_python


def run_stage(stage, run_id, expected_commit, *, root=ROOT, actions=None, fingerprint=None, revision=None):
    if stage not in ("tests", "build", "service") or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", run_id):
        raise ValueError("Invalid CI stage or run ID")
    if not re.fullmatch(r"[a-fA-F0-9]{40,64}", expected_commit):
        raise ValueError("CI requires an exact commit hash")
    git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    current_commit = (revision or (lambda: subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True, env=git_env).strip()))()
    if current_commit.lower() != expected_commit.lower():
        raise RuntimeError("Checkout does not match the triggered commit")
    if revision is None:
        dirty = subprocess.check_output(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=normal"], env=git_env)
        if dirty.strip():
            raise RuntimeError("CI requires a clean checkout of the triggered commit")
    fp = fingerprint or (lambda: source_fingerprint(root))
    directory = root / ".quality/ci" / run_id
    report = directory / "state.json"
    if stage == "tests":
        state = {"schema_version": 1, "run_id": run_id, "commit": current_commit,
                 "fingerprint": fp(), "stages": {}, "started_at": utc_now()}
        event_path = root / ".quality/event.json"
        if event_path.is_file():
            event = json.loads(event_path.read_text(encoding="utf-8"))
            if event.get("source") != current_commit:
                raise RuntimeError("PR event does not match checkout")
            state["event"] = event
    else:
        if not report.is_file():
            raise RuntimeError("Missing previous stage state")
        state = json.loads(report.read_text(encoding="utf-8"))
        previous = "tests" if stage == "build" else "build"
        if state.get("run_id") != run_id or state.get("commit") != current_commit or state["stages"].get(previous, {}).get("status") != "passed":
            raise RuntimeError("Previous stage did not pass for this build")
        if stage in state["stages"]:
            raise RuntimeError("Stage already attempted; restart from tests with a new build ID")
    state["stages"][stage] = {"status": "running", "started_at": utc_now()}
    write_json(report, state)
    try:
        if fp() != state["fingerprint"]:
            raise RuntimeError("Inputs changed between CI stages")
        archive = directory / "build/application.zip"
        if stage == "service":
            checksum = state["stages"]["build"]["result"]["sha256"]
            if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != checksum:
                raise RuntimeError("Build artifact missing or changed")
        actual = actions or {
            "tests": lambda: test_python.run(root=root, output=directory / "tests"),
            "build": lambda: build_project.run(root=root, output=directory / "build"),
            "service": lambda: smoke_service.run(root=root, output=directory / "service", archive=archive),
        }
        result = actual[stage]()
        if fp() != state["fingerprint"]:
            raise RuntimeError("Inputs changed during CI stage")
        state["stages"][stage].update(status="passed", result=result)
    except Exception as exc:
        state["stages"][stage].update(status="failed", error=str(exc))
        raise
    finally:
        state["stages"][stage]["finished_at"] = utc_now()
        write_json(report, state)
    return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["tests", "build", "service"])
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    try:
        result = run_stage(args.stage, args.run_id, args.commit)
        print(f"PASSED: {args.stage}; run={args.run_id}; commit={result['commit']}")
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
