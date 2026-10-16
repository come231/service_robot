"""架构门禁：分层与依赖方向（《v3》§1.1 / §1.3 / §2.3(c)）。

这些不是风格检查，是「可替换」能成立的机械保证：
一旦有人绕过 compat 直接 import langchain，或让 impl 之间互相依赖，
本文件立刻失败。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import cs_framework

SRC = Path(cs_framework.__file__).parent
COMPAT = SRC / "compat" / "lc.py"

# 只允许 compat/lc.py 导入的包
PINNED_INTERFACE_PKGS = {"langchain_core", "langchain_text_splitters"}

# impl 之间唯一允许共享的工具模块
SHARED_IMPL_UTILS = {"text"}

STDLIB = set(sys.stdlib_module_names)


def py_files(root: Path):
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def abs_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out.append(node.module)
    return out


def same_package_imports(path: Path) -> list[str]:
    """返回**留在本包内**的相对导入目标模块名。

    只有 level == 1 才是同包导入（`from .text import x`）；
    level >= 2 是往上一层（`from ..compat.lc import Document`），不算同包，必须放行。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
            out.append(node.module.split(".")[0])
    return out


def test_langchain_only_imported_from_compat():
    offenders = []
    for p in py_files(SRC):
        if p == COMPAT:
            continue
        for mod in abs_imports(p):
            if mod.split(".")[0] in PINNED_INTERFACE_PKGS:
                offenders.append(f"{p.relative_to(SRC)} → {mod}")
    assert not offenders, (
        "只有 compat/lc.py 可以导入 LangChain；违反者：\n" + "\n".join(offenders)
    )


def test_interfaces_depend_only_on_stdlib_and_compat():
    offenders = []
    for p in py_files(SRC / "interfaces"):
        for mod in abs_imports(p):
            root = mod.split(".")[0]
            if root in STDLIB or root == "cs_framework":
                continue
            offenders.append(f"{p.relative_to(SRC)} → {mod}")
    assert not offenders, (
        "interfaces/ 必须只依赖标准库与 compat；违反者：\n" + "\n".join(offenders)
    )


def test_impl_modules_do_not_import_each_other():
    offenders = []
    for p in py_files(SRC / "impl"):
        if p.name == "__init__.py":
            continue
        me = p.stem
        for target in same_package_imports(p):
            if target in SHARED_IMPL_UTILS or target == me:
                continue
            offenders.append(f"impl/{p.name} → impl/{target}.py")
    assert not offenders, (
        "impl 之间不得互相 import（共享工具请放 impl/text.py 并登记到 SHARED_IMPL_UTILS）；"
        "违反者：\n" + "\n".join(offenders)
    )


def test_compat_declares_a_version_pin():
    text = COMPAT.read_text(encoding="utf-8")
    assert "PINNED" in text and "1.6.10" in text, "compat/lc.py 必须保留精确版本锁"
    assert "INTERFACE_WHITELIST" in text, "compat/lc.py 必须保留接口类型白名单"


def test_whitelist_only_contains_importable_langchain_types():
    from cs_framework.compat.lc import INTERFACE_WHITELIST

    assert INTERFACE_WHITELIST, "白名单不应为空"
    for name, obj in INTERFACE_WHITELIST.items():
        assert isinstance(obj, type), f"白名单项 {name} 不是类型"
