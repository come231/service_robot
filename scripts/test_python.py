"""Strict Python test stage. Skips and expected failures block submission."""
import os
from pathlib import Path
import sys
import tempfile

from quality_common import ROOT, require_clean_junit, run_command, write_json


def run(root=ROOT, output=None):
    output = Path(output or root / ".quality/tests").resolve()
    output.mkdir(parents=True, exist_ok=True)
    (output / "result.json").unlink(missing_ok=True)
    junit = output / "pytest.xml"
    junit.unlink(missing_ok=True)
    env = dict(os.environ)
    env.pop("PYTEST_ADDOPTS", None)
    env.update(PYTHONUTF8="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
               PYTHONPATH=os.pathsep.join([str(root / "backend/src"), str(root / "backend"), str(root / "scripts")]))
    with tempfile.TemporaryDirectory(prefix="cs-tests-") as isolated:
        run_command([sys.executable, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider", "-p", "quality_pytest",
                     "-o", "addopts=", "-o", "xfail_strict=true",
                     "--basetemp", str(Path(isolated) / "pytest"),
                     "-c", str(root / "backend/pyproject.toml"),
                     str(root / "backend/tests"), str(root / "scripts/tests"),
                     f"--junitxml={junit}"], cwd=isolated, env=env,
                    log_path=output / "pytest.log")
        count = require_clean_junit(junit)
        run_command([sys.executable, "-m", "evals.run", "--json"], cwd=isolated, env=env,
                    log_path=output / "evals.log", timeout=120)
    run_command([sys.executable, str(root / "skills/feature-docs/scripts/validate_docs.py")],
                cwd=root, log_path=output / "docs.log", timeout=30)
    result = {"status": "passed", "tests": count, "skipped": 0,
              "junit": str(junit), "evaluation": "offline"}
    write_json(output / "result.json", result)
    return result


if __name__ == "__main__":
    try:
        print(run())
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
