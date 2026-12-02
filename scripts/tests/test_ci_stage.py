import hashlib
import json
from pathlib import Path
import sys
import subprocess
import os

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ci_stage import run_stage

COMMIT = "a" * 40


def invoke(tmp_path, stage, *, fingerprint="stable", actions=None):
    return run_stage(stage, "test-build", COMMIT, root=tmp_path,
                     revision=lambda: COMMIT, fingerprint=lambda: fingerprint,
                     actions=actions or {"tests": lambda: {"tests": 1}})


def test_build_cannot_run_without_tests(tmp_path):
    with pytest.raises(RuntimeError, match="Missing previous"):
        invoke(tmp_path, "build")


def test_changed_source_blocks_following_stage(tmp_path):
    invoke(tmp_path, "tests")
    with pytest.raises(RuntimeError, match="Inputs changed"):
        invoke(tmp_path, "build", fingerprint="changed")


def test_failed_test_is_not_a_build_permit(tmp_path):
    def fail():
        raise RuntimeError("test failure")
    with pytest.raises(RuntimeError):
        invoke(tmp_path, "tests", actions={"tests": fail})
    with pytest.raises(RuntimeError, match="Previous stage"):
        invoke(tmp_path, "build")


def test_changed_artifact_blocks_startup(tmp_path):
    invoke(tmp_path, "tests")
    def build():
        path = tmp_path / ".quality/ci/test-build/build/application.zip"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"built")
        return {"sha256": hashlib.sha256(b"built").hexdigest()}
    invoke(tmp_path, "build", actions={"build": build})
    (tmp_path / ".quality/ci/test-build/build/application.zip").write_bytes(b"tampered")
    with pytest.raises(RuntimeError, match="artifact missing or changed"):
        invoke(tmp_path, "service", actions={"service": lambda: {}})


def test_same_commit_and_artifact_can_complete_three_stages(tmp_path):
    invoke(tmp_path, "tests")
    def build():
        path = tmp_path / ".quality/ci/test-build/build/application.zip"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"built")
        return {"sha256": hashlib.sha256(b"built").hexdigest()}
    invoke(tmp_path, "build", actions={"build": build})
    state = invoke(tmp_path, "service", actions={"service": lambda: {"health": True}})
    assert [value["status"] for value in state["stages"].values()] == ["passed"] * 3


def test_cli_checkout_must_not_contain_uncommitted_inputs(tmp_path):
    # A real pre-commit hook may export GIT_INDEX_FILE/GIT_DIR for the user's
    # repository. Never let the isolated fixture write through those variables.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, env=env)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=CI test", "-c", "user.email=ci@example.invalid",
                    "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={tmp_path / 'fixture-hooks'}",
                    "commit", "--allow-empty", "-m", "fixture"], check=True, capture_output=True, env=env)
    commit = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], text=True, env=env).strip()
    (tmp_path / "unexpected.py").write_text("uncommitted input")
    with pytest.raises(RuntimeError, match="clean checkout"):
        run_stage("tests", "dirty-input", commit, root=tmp_path,
                  actions={"tests": lambda: {}}, fingerprint=lambda: "stable")
