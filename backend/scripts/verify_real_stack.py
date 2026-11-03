"""真实模型 + Milvus 的一次性端到端验收，不复用生产集合。"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path
import uuid

from fastapi.testclient import TestClient

from cs_framework.api.app import build_app
from cs_framework.config import load_model_config

ROOT = Path(__file__).resolve().parents[1]


def parse_sse(text: str):
    event = None
    for line in text.splitlines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            yield event, json.loads(line[5:])


def done(response):
    response.raise_for_status()
    frames = list(parse_sse(response.text))
    return next(data for event, data in reversed(frames) if event == "done"), frames


def main() -> int:
    cfg = load_model_config()
    if not cfg.llm.ready or not cfg.embedder.ready:
        raise RuntimeError("真实模型未就绪，请先运行 python -m cs_framework.config check --live")
    if cfg.vectorstore.kind != "milvus":
        raise RuntimeError("models.toml 的 vectorstore.kind 必须是 milvus")
    collection = "cs_real_verify_" + uuid.uuid4().hex[:10]
    cfg = dataclasses.replace(cfg, vectorstore=dataclasses.replace(
        cfg.vectorstore, collection=collection, on_unreachable="fail"))
    app = build_app(kb_path=str(ROOT / "evals" / "fixtures" / "kb"),
                    model_config=cfg, checkpointer_kind="memory")
    try:
        with TestClient(app) as client:
            pipeline = app.state.pipeline
            assert pipeline.config.vectorstore == "milvus"
            assert pipeline.config.llm == "openai" and pipeline.config.embedder == "openai"
            assert pipeline.store.count() > 0
            answer, frames = done(client.post("/api/chat", json={"message": "客服几点上班？"}))
            assert answer["stage"] == "answered" and answer["citations"]
            assert any(event == "token" for event, _ in frames)
            handoff, _ = done(client.post("/api/chat", json={"message": "我要转人工"}))
            assert handoff["stage"] == "handoff"
            print("PASS real embedding -> Milvus index -> retrieval")
            print("PASS retrieved context -> real LLM stream -> citations")
            print("PASS handoff routing with real stack")
            print(f"All real-stack checks passed (temporary collection: {collection}).")
    finally:
        try:
            app.state.pipeline.store.drop()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
