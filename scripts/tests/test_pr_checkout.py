import importlib.util
import json
import os
from pathlib import Path
import subprocess

import pytest

spec = importlib.util.spec_from_file_location("pr_checkout", Path(__file__).resolve().parents[2] / "ci/pr_checkout.py")
checkout = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checkout)


@pytest.fixture
def origin_cache(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key, raising=False)
    origin, cache = tmp_path / "origin", tmp_path / "cache"
    def git(path, *args):
        return subprocess.check_output(["git", "-c", "user.name=CI fixture", "-c", "user.email=ci@example.invalid",
                                        "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={tmp_path / 'no-hooks'}",
                                        "-C", str(path), *args], stderr=subprocess.PIPE, text=True).strip()
    origin.mkdir()
    git(origin, "init", "-q")
    git(origin, "commit", "--allow-empty", "-m", "target")
    target = git(origin, "rev-parse", "HEAD")
    git(origin, "switch", "-c", "codex/feat/example")
    git(origin, "commit", "--allow-empty", "-m", "source")
    source = git(origin, "rev-parse", "HEAD")
    subprocess.run(["git", "clone", "-q", str(origin), str(cache)], check=True)
    return cache, source, target


def test_pr_checkout_tests_source_not_target(origin_cache):
    cache, source, target = origin_cache
    result = checkout.prepare(cache, "run-1", source, target)
    assert subprocess.check_output(["git", "-C", str(result), "rev-parse", "HEAD"], text=True).strip() == source
    event = json.loads((result / ".quality/event.json").read_text())
    assert event == {"kind": "pr", "source": source, "target": target}


def test_unknown_external_commit_never_creates_checkout(origin_cache):
    cache, _, target = origin_cache
    with pytest.raises((RuntimeError, subprocess.CalledProcessError)):
        checkout.prepare(cache, "external", "f" * 40, target)
    assert not (cache / ".quality/ci-checkouts/external").exists()


def test_pr_checkout_rejects_path_traversal(origin_cache):
    cache, source, target = origin_cache
    with pytest.raises(ValueError):
        checkout.prepare(cache, "../outside", source, target)
