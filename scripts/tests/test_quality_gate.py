import json
from pathlib import Path
import sys
import hashlib
import zipfile
import os
import subprocess

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import quality_common as quality
from smoke_service import unpack_verified


def test_failed_stage_stops_build_and_service_and_writes_report(tmp_path):
    called = []

    def fail_tests():
        called.append("tests")
        raise RuntimeError("required test failed")

    report = tmp_path / "report.json"
    ok = quality.execute_pipeline(
        [("tests", fail_tests), ("build", lambda: called.append("build")),
         ("service", lambda: called.append("service"))], report, lambda: "revision-a"
    )
    assert ok is False
    assert called == ["tests"]
    result = json.loads(report.read_text(encoding="utf-8"))
    assert result["status"] == "failed"
    assert [s["status"] for s in result["stages"]] == ["failed", "not_run", "not_run"]


def test_all_three_stages_pass_in_order(tmp_path):
    called = []

    def action(name):
        called.append(name)
        return {"checked": name}

    stages = [(name, lambda name=name: action(name)) for name in ("tests", "build", "service")]
    report = tmp_path / "report.json"
    assert quality.execute_pipeline(stages, report, lambda: "stable") is True
    assert called == ["tests", "build", "service"]
    assert json.loads(report.read_text(encoding="utf-8"))["status"] == "passed"


def test_changed_inputs_invalidate_validation_and_prevent_next_stage(tmp_path):
    versions = iter(["before", "before", "after"])
    called = []
    report = tmp_path / "report.json"
    assert quality.execute_pipeline(
        [(name, lambda name=name: called.append(name)) for name in ("tests", "build", "service")],
        report, lambda: next(versions)
    ) is False
    assert called == ["tests"]
    assert json.loads(report.read_text(encoding="utf-8"))["status"] == "failed"


@pytest.mark.parametrize("content", [
    "<testsuites><testsuite/></testsuites>",
    "<testsuites><testsuite><testcase name='external'><skipped/></testcase></testsuite></testsuites>",
    "<testsuites><testsuite><testcase name='bad'><failure/></testcase></testsuite></testsuites>",
    "<testsuites><testsuite><testcase name='bad'><error/></testcase></testsuite></testsuites>",
])
def test_required_tests_cannot_pass_with_skips_failures_or_no_cases(tmp_path, content):
    report = tmp_path / "junit.xml"
    report.write_text(content, encoding="utf-8")
    with pytest.raises(RuntimeError):
        quality.require_clean_junit(report)


def test_clean_junit_counts_executed_cases(tmp_path):
    report = tmp_path / "junit.xml"
    report.write_text("<testsuites><testsuite><testcase name='one'/><testcase name='two'/></testsuite></testsuites>")
    assert quality.require_clean_junit(report) == 2


@pytest.mark.parametrize("name,expected_data,actual_data", [
    ("../escaped.txt", b"expected", b"expected"),
    ("backend/app.py", b"expected", b"modified"),
])
def test_artifact_path_escape_and_checksum_tampering_are_rejected(tmp_path, name, expected_data, actual_data):
    archive = tmp_path / "application.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(name, actual_data)
        bundle.writestr("build-manifest.json", json.dumps({"files": {name: hashlib.sha256(expected_data).hexdigest()}}))
    target = tmp_path / "unpacked"
    target.mkdir()
    with pytest.raises(RuntimeError):
        unpack_verified(archive, target)
    assert not (tmp_path / "escaped.txt").exists()


def test_archive_roundtrip_uses_verified_built_bytes(tmp_path):
    archive = tmp_path / "application.zip"
    data = b"print(42)\n"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("backend/app.py", data)
        bundle.writestr("build-manifest.json", json.dumps({"files": {"backend/app.py": hashlib.sha256(data).hexdigest()}}))
    target = tmp_path / "unpacked"
    target.mkdir()
    unpack_verified(archive, target)
    assert (target / "backend/app.py").read_bytes() == data


def test_missing_stage_never_generates_a_success_permit(tmp_path):
    report = tmp_path / "report.json"
    assert quality.execute_pipeline([], report, lambda: "stable") is False
    assert json.loads(report.read_text(encoding="utf-8"))["status"] == "failed"


def test_nonstrict_xpass_still_blocks_submission(tmp_path):
    case = tmp_path / "test_xpass.py"
    case.write_text("import pytest\n@pytest.mark.xfail(strict=False)\ndef test_case():\n    assert True\n", encoding="utf-8")
    config = tmp_path / "pytest.ini"
    config.write_text("[pytest]\n", encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]),
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONUTF8="1")
    env.pop("PYTEST_ADDOPTS", None)
    result = subprocess.run([sys.executable, "-m", "pytest", "-p", "quality_pytest",
                             "-p", "no:cacheprovider", "-o", "xfail_strict=true",
                             "-c", str(config), str(case), "-q"],
                            cwd=tmp_path, env=env, capture_output=True, encoding="utf-8", timeout=30)
    assert "xpassed" in result.stdout.lower(), result.stdout + result.stderr
    assert result.returncode != 0, "A per-test strict=False must not bypass the gate"
