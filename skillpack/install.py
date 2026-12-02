"""Install selected bundled skills without overwriting existing skills."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

PACK = Path(__file__).resolve().parent


def install(target, names, *, dry_run=False):
    manifest = json.loads((PACK / "manifest.json").read_text(encoding="utf-8"))
    available = {item["name"]: item for item in manifest["skills"]}
    selected = list(dict.fromkeys(names or available))
    target = Path(target).expanduser().resolve()
    for name in selected:
        if name not in available or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
            raise ValueError(f"未知技能：{name}")
        source = PACK / "skills" / name
        if not (source / "SKILL.md").is_file() or not (source / "agents/openai.yaml").is_file():
            raise ValueError(f"技能文件不完整：{name}")
        if any(p.is_symlink() for p in [source, *source.rglob("*")]):
            raise ValueError(f"技能目录包含链接：{name}")
        destination = target / name
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(f"目标已存在，不覆盖：{destination}")
    plan = [{"技能": available[n]["display_name"], "标识": n, "目标": str(target / n)} for n in selected]
    if dry_run:
        return {"预览": True, "安装计划": plan}
    target.mkdir(parents=True, exist_ok=True)
    installed = []
    with tempfile.TemporaryDirectory(prefix=".skill-install-", dir=target) as staging:
        staged = Path(staging)
        for name in selected:
            shutil.copytree(PACK / "skills" / name, staged / name)
        try:
            for name in selected:
                destination = target / name
                # Recheck after staging; rename does not overwrite an existing directory.
                if destination.exists() or destination.is_symlink():
                    raise FileExistsError(f"安装期间出现同名目录：{destination}")
                (staged / name).rename(destination)
                installed.append(name)
        except Exception:
            for name in reversed(installed):
                (target / name).rename(staged / name)
            raise
    return {"预览": False, "安装计划": plan}


def main():
    parser = argparse.ArgumentParser(description="安装完整开发流程技能包；中文界面，不覆盖已有技能。")
    parser.add_argument("--list", action="store_true", help="列出技能中文名称与调用命令")
    parser.add_argument("--dry-run", action="store_true", help="只预览，不写入目标目录")
    parser.add_argument("--target", type=Path, help="安装目录；默认CODEX_HOME/skills或用户.codex/skills")
    parser.add_argument("--skills", nargs="+", help="仅安装指定英文标识的技能；默认全部")
    args = parser.parse_args()
    if args.list:
        print((PACK / "manifest.json").read_text(encoding="utf-8"))
        return 0
    target = args.target or Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "skills"
    print(json.dumps(install(target, args.skills, dry_run=args.dry_run), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        print(f"安装失败：{exc}", file=sys.stderr)
        sys.exit(1)
