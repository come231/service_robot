"""黄金评测集运行器的自测。

评测集本身也是代码：用例格式错、判分逻辑错，都会让「全绿」变成假象。
"""

from __future__ import annotations

import json

import pytest

from evals.run import DEFAULT_CASES, Case, evaluate, load_cases, run_cases


def test_shipped_cases_are_valid():
    cases = load_cases(DEFAULT_CASES)
    assert len(cases) >= 8
    assert len({c.id for c in cases}) == len(cases)
    assert {c.expect for c in cases} == {"answer", "refuse", "handoff"}


def test_offline_run_of_shipped_cases_passes():
    report = run_cases(load_cases(DEFAULT_CASES))
    assert report["failed"] == 0, report
    assert report["passed"] == report["total"]


def test_load_cases_rejects_unknown_expect(tmp_path):
    p = tmp_path / "cases.jsonl"
    p.write_text(json.dumps({"id": "x", "question": "q", "expect": "maybe"}) + "\n",
                 encoding="utf-8")
    with pytest.raises(ValueError, match="expect"):
        load_cases(p)


def test_load_cases_rejects_duplicate_id(tmp_path):
    p = tmp_path / "cases.jsonl"
    line = json.dumps({"id": "x", "question": "q", "expect": "handoff"})
    p.write_text(line + "\n" + line + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="重复"):
        load_cases(p)


def test_evaluate_reports_missing_fact():
    ok, detail = evaluate(
        Case(id="x", question="q", expect="answer", must_include=["不存在"]),
        [("token", {"text": "根据资料：营业时间"}),
         ("done", {"stage": "answered", "citations": []})],
    )
    assert not ok
    assert "不存在" in detail


def test_evaluate_checks_citation_source():
    ok, detail = evaluate(
        Case(id="x", question="q", expect="answer", citations=["01-hours.md"]),
        [("token", {"text": "9:00 到 21:00"}),
         ("done", {"stage": "answered", "citations": [{"doc_id": "02-refund.md#0"}]})],
    )
    assert not ok
    assert "01-hours.md" in detail


def test_evaluate_distinguishes_handoff_from_answer():
    ok, detail = evaluate(
        Case(id="x", question="我要转人工", expect="handoff"),
        [("handoff", {"reason": "用户明确要求人工"}),
         ("done", {"stage": "handoff"})],
    )
    assert ok
    assert "用户明确要求人工" in detail
