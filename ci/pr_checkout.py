"""Administrator-installed helper: prepare an internal PR source commit only."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess


def prepare(cache, run_id, source, target):
    cache = Path(cache).resolve()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", run_id) or any(not re.fullmatch(r"[a-f0-9]{40,64}", sha) for sha in (source, target)):
        raise ValueError("Invalid build ID or commit")
    env = {key: value for key, value in os.environ.items()
           if key not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"}}

    def git(*args):
        return subprocess.check_output(["git", "-C", str(cache), *args], env=env, stderr=subprocess.PIPE, text=True).strip()

    git("fetch", "--no-tags", "origin", "+refs/heads/*:refs/remotes/origin/*")
    branches = git("for-each-ref", "--contains=" + source, "--format=%(refname)", "refs/remotes/origin/").splitlines()
    if not any(branch.startswith("refs/remotes/origin/codex/feat/") for branch in branches):
        raise RuntimeError("PR source is not reachable from a trusted internal feature branch")
    git("cat-file", "-e", target + "^{commit}")
    checkout = cache / ".quality/ci-checkouts" / run_id
    if checkout.exists():
        raise RuntimeError("Checkout already exists; start a new build")
    checkout.parent.mkdir(parents=True, exist_ok=True)
    git("worktree", "add", "--detach", str(checkout), source)
    if git("-C", str(checkout), "rev-parse", "HEAD") != source:
        raise RuntimeError("Checkout SHA mismatch")
    evidence = checkout / ".quality"
    evidence.mkdir(exist_ok=True)
    (evidence / "event.json").write_text(json.dumps({"kind": "pr", "source": source, "target": target}), encoding="utf-8")
    return checkout


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cache", "run-id", "source", "target"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    prepare(args.cache, args.run_id, args.source, args.target)
