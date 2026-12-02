"""Submission gate: tests -> build -> startup smoke. Never commits automatically."""
import argparse
from pathlib import Path
import subprocess
import sys

import build_project
from quality_common import ROOT, execute_pipeline, source_fingerprint
import smoke_service
import test_python


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-staged", action="store_true",
                        help="Reject unstaged and untracked non-ignored files before validating a commit")
    args = parser.parse_args()
    report = ROOT / ".quality/precommit-report.json"

    def check_inputs():
        if args.require_staged:
            changed = subprocess.run(["git", "-C", str(ROOT), "diff", "--quiet", "--no-ext-diff"]).returncode
            new = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "--others", "--exclude-standard", "-z"])
            if changed or new:
                raise RuntimeError("Commit input differs from the worktree: stage intended files or use an isolated worktree; nothing was staged automatically")
        return source_fingerprint()

    build_result = {}

    def build():
        build_result.update(build_project.run())
        return build_result

    def smoke():
        return smoke_service.run(archive=Path(build_result["archive"]))

    ok = execute_pipeline([("tests", test_python.run), ("build", build), ("service", smoke)], report, check_inputs)
    print(f"{'PASSED' if ok else 'BLOCKED'}: {report}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
