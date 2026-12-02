"""最小黄金评测集运行器。

默认走离线链路（占位生成 + Hash 向量 + 内存 Qdrant）：不联网、不花钱，
但只能验证「检索 → 拒答/转人工 → 引用」这条机制，不能证明真实模型的回答质量。
`--live` 才换成 `.env` 里的真实模型。

口径与用例格式见同目录 README.md。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

BACKEND = Path(__file__).resolve().parents[1]
SRC = BACKEND / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fastapi.testclient import TestClient  # noqa: E402

from cs_framework.api.app import build_app  # noqa: E402

HERE = Path(__file__).resolve().parent
DEFAULT_CASES = HERE / "cases.jsonl"
DEFAULT_KB = HERE / "fixtures" / "kb"

# 刻意不存在的路径：空知识库 = 拒答主路径（与 tests 里的做法一致）。
EMPTY_KB = HERE / "fixtures" / "empty-kb-does-not-exist"

VALID_EXPECT = {"answer", "refuse", "handoff"}
VALID_KB = {"main", "empty"}


@dataclass(frozen=True)
class Case:
    id: str
    question: str
    expect: str
    kb: str = "main"
    must_include: tuple[str, ...] = ()
    must_not_include: tuple[str, ...] = ()
    citations: tuple[str, ...] = ()
    reason: str | None = None


def _str_tuple(raw: Any, *, field: str, where: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(x, str) and x for x in raw):
        raise ValueError(f"{where}: {field} 必须是字符串数组")
    return tuple(raw)


def load_cases(path: str | Path = DEFAULT_CASES) -> list[Case]:
    """读 JSONL。格式错误直接报出文件与行号，不静默跳过。"""
    path = Path(path)
    cases: list[Case] = []
    seen: set[str] = set()
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        where = f"{path}:{lineno}"
        try:
            raw = json.loads(stripped)
        except json.JSONDecodeError as e:
            raise ValueError(f"{where} 不是合法 JSON：{e}") from e
        if not isinstance(raw, dict):
            raise ValueError(f"{where} 必须是一个 JSON 对象")

        missing = [k for k in ("id", "question", "expect") if not raw.get(k)]
        if missing:
            raise ValueError(f"{where} 缺少字段：{', '.join(missing)}")
        cid = str(raw["id"])
        if cid in seen:
            raise ValueError(f"{where} id 重复：{cid}")
        seen.add(cid)

        expect = str(raw["expect"])
        if expect not in VALID_EXPECT:
            raise ValueError(f"{where} expect 只能是 {sorted(VALID_EXPECT)}，收到 {expect!r}")
        kb = str(raw.get("kb") or "main")
        if kb not in VALID_KB:
            raise ValueError(f"{where} kb 只能是 {sorted(VALID_KB)}，收到 {kb!r}")

        cases.append(Case(
            id=cid,
            question=str(raw["question"]),
            expect=expect,
            kb=kb,
            must_include=_str_tuple(raw.get("must_include"), field="must_include", where=where),
            must_not_include=_str_tuple(raw.get("must_not_include"),
                                        field="must_not_include", where=where),
            citations=_str_tuple(raw.get("citations"), field="citations", where=where),
            reason=str(raw["reason"]) if raw.get("reason") else None,
        ))

    if not cases:
        raise ValueError(f"{path} 里没有任何用例")
    return cases


def parse_sse(text: str) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    event = None
    for line in text.splitlines():
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            raw = line.split(":", 1)[1].strip()
            out.append((event, json.loads(raw) if raw else {}))
    return out


def _norm(text: str) -> str:
    """判分前归一：去掉所有空白、转小写。这样「7 天」与「7天」等价。"""
    return "".join(text.split()).lower()


def evaluate(case: Case, frames: Iterable[tuple[str, dict]]) -> tuple[bool, str]:
    stage: str | None = None
    text = ""
    citations: list[Any] = []
    refusal: dict = {}
    handoff: dict = {}

    for event, data in frames:
        if event == "token":
            text += str(data.get("text") or "")
        elif event == "error":
            return False, f"流内错误：{data.get('message')}"
        elif event == "refusal":
            refusal = data
        elif event == "handoff":
            handoff = data
        elif event == "done":
            stage = data.get("stage")
            citations = data.get("citations") or []

    if case.expect == "answer":
        if stage != "answered":
            return False, f"期望作答，实际 stage={stage!r}"
        haystack = _norm(text)
        missing = [x for x in case.must_include if _norm(x) not in haystack]
        if missing:
            return False, "回答缺少：" + "、".join(missing) + f"；实际：{text[:100]!r}"
        bad = [x for x in case.must_not_include if _norm(x) in haystack]
        if bad:
            return False, "回答出现不应包含：" + "、".join(bad)
        got = {str(c.get("doc_id", "")).split("#", 1)[0]
               for c in citations if isinstance(c, dict)}
        missing_cites = [s for s in case.citations if s not in got]
        if missing_cites:
            return False, "引用缺少：" + "、".join(missing_cites) + f"；实际：{sorted(got)}"
        return True, f"answered，引用 {len(citations)} 条"

    if case.expect == "refuse":
        if stage != "refused":
            return False, f"期望拒答，实际 stage={stage!r}"
        if case.reason and refusal.get("reason") != case.reason:
            return False, f"拒答原因 {refusal.get('reason')!r} != {case.reason!r}"
        return True, f"refused，reason={refusal.get('reason')}"

    if stage != "handoff":
        return False, f"期望转人工，实际 stage={stage!r}"
    return True, f"handoff，reason={handoff.get('reason')}"


def _make_app(kb_path: str | Path, *, live: bool):
    # 评测固定用内存 Qdrant：不依赖 Docker 里的 Milvus，结果可复现。
    return build_app(kb_path=str(kb_path), checkpointer_kind="memory",
                     vectorstore_kind="qdrant", force_placeholders=not live)


def _live_ready(app) -> tuple[bool, str]:
    cfg = app.state.pipeline.config
    llm = getattr(cfg, "llm", "")
    embedder = getattr(cfg, "embedder", "")
    if llm != "openai" or embedder != "openai":
        return False, f"生成层={llm!r}，向量层={embedder!r}（已回退占位实现）"
    return True, f"生成层={llm}，向量层={embedder}"


def run_cases(cases: list[Case], *, live: bool = False,
              kb_path: str | Path = DEFAULT_KB,
              only: set[str] | None = None) -> dict:
    selected = [c for c in cases if not only or c.id in only]
    if not selected:
        raise ValueError("筛选后没有用例")

    # 空知识库启动时本来会打一条 warning（索引失败但服务继续），
    # 评测里这是预期行为，不要让它淹没结果。
    logging.getLogger("cs_framework").setLevel(logging.ERROR)

    report: dict[str, Any] = {
        "mode": "live" if live else "offline",
        "total": len(selected),
        "passed": 0,
        "failed": 0,
        "cases": [],
    }
    run_id = uuid.uuid4().hex[:8]

    with ExitStack() as stack:
        clients: dict[str, TestClient] = {}
        apps: dict[str, Any] = {}
        if any(c.kb == "main" for c in selected):
            apps["main"] = _make_app(kb_path, live=live)
            clients["main"] = stack.enter_context(TestClient(apps["main"]))
        if any(c.kb == "empty" for c in selected):
            apps["empty"] = _make_app(EMPTY_KB, live=live)
            clients["empty"] = stack.enter_context(TestClient(apps["empty"]))

        if live:
            ok, why = _live_ready(apps.get("main") or next(iter(apps.values())))
            report["live_ready"] = ok
            report["live_detail"] = why
            if not ok:
                report["error"] = "live 模式未就绪：" + why
                return report

        for case in selected:
            response = clients[case.kb].post("/api/chat", json={
                "message": case.question,
                "thread_id": f"eval-{run_id}-{case.id}",
            })
            if response.status_code != 200:
                ok, detail = False, f"HTTP {response.status_code}: {response.text[:120]}"
            else:
                ok, detail = evaluate(case, parse_sse(response.text))
            report["passed" if ok else "failed"] += 1
            report["cases"].append({
                "id": case.id, "ok": ok, "detail": detail,
                "expect": case.expect, "kb": case.kb,
            })

    return report


def _print_report(report: dict) -> None:
    mode = "实时（真实模型）" if report["mode"] == "live" else "离线（占位模型）"
    print(f"黄金评测集 · {mode}")
    if report.get("live_detail"):
        print(f"模型层：{report['live_detail']}")
    if report.get("error"):
        print(report["error"])
        return
    for item in report["cases"]:
        mark = "PASS" if item["ok"] else "FAIL"
        print(f"{mark}  {item['id']:<18} {item['detail']}")
    print(f"\n合计：{report['passed']} 通过 / {report['failed']} 失败"
          f"（共 {report['total']} 条）")


def _configure_stdio() -> None:
    """Windows GBK 控制台/管道下也能正常打印中文与 ✅/⚠（同 config CLI）。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    ap = argparse.ArgumentParser(description="智能客服框架 · 最小黄金评测集")
    ap.add_argument("--cases", default=str(DEFAULT_CASES), help="JSONL 用例文件")
    ap.add_argument("--kb", default=str(DEFAULT_KB), help="主知识库目录")
    ap.add_argument("--live", action="store_true",
                    help="调用真实模型（需 backend/.env 里的 key）")
    ap.add_argument("--only", default="", help="只跑指定 id，逗号分隔")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = ap.parse_args(argv)

    try:
        cases = load_cases(args.cases)
        only = {x.strip() for x in args.only.split(",") if x.strip()}
        report = run_cases(cases, live=args.live, kb_path=args.kb, only=only)
    except (ValueError, OSError) as e:
        print(f"评测无法开始：{e}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_report(report)

    if report.get("error"):
        return 2
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
