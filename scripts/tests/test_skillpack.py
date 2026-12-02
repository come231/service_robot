import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("skillpack_install", Path(__file__).resolve().parents[2] / "skillpack/install.py")
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


def test_preview_does_not_create_target(tmp_path):
    target = tmp_path / "skills"
    result = installer.install(target, ["dev-tdd"], dry_run=True)
    assert not target.exists()
    assert result["安装计划"][0]["技能"] == "TDD测试驱动开发"


def test_selected_skill_is_self_contained(tmp_path):
    installer.install(tmp_path, ["dev-standards"])
    assert (tmp_path / "dev-standards/references/开发规范.md").is_file()
    assert (tmp_path / "dev-standards/agents/openai.yaml").is_file()
    assert not (tmp_path / "dev-git").exists()


def test_conflict_rejects_entire_plan_without_overwrite(tmp_path):
    existing = tmp_path / "dev-spec"
    existing.mkdir()
    marker = existing / "keep.txt"
    marker.write_text("user content")
    with pytest.raises(FileExistsError):
        installer.install(tmp_path, ["dev-git", "dev-spec"])
    assert marker.read_text() == "user content"
    assert not (tmp_path / "dev-git").exists()


def test_full_install_matches_manifest_and_retains_chinese_prompts(tmp_path):
    manifest = json.loads((installer.PACK / "manifest.json").read_text(encoding="utf-8"))
    result = installer.install(tmp_path, [])
    assert len(result["安装计划"]) == 10
    assert {p.name for p in tmp_path.iterdir()} == {item["name"] for item in manifest["skills"]}
    for item in manifest["skills"]:
        metadata = (tmp_path / item["name"] / "agents/openai.yaml").read_text(encoding="utf-8")
        assert item["display_name"] in metadata
        assert "$" + item["name"] in metadata


def test_unknown_skill_rejects_without_writing(tmp_path):
    target = tmp_path / "skills"
    with pytest.raises(ValueError):
        installer.install(target, ["../escape"])
    assert not target.exists()
