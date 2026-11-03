from __future__ import annotations

from pathlib import Path

import pytest
from qdrant_client import QdrantClient

from cs_framework.pipeline import PipelineConfig, RagPipeline
from cs_framework.profiles import build_registry

FIXTURE = Path(__file__).parent / "fixtures" / "toy_kb"


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    """Tests must never reuse local customer histories or workflow state."""
    monkeypatch.setenv("CS_MEMORY_DB", str(tmp_path / "memory.sqlite3"))
    monkeypatch.setenv("CS_WORKFLOW_DB", str(tmp_path / "workflows.sqlite3"))
    monkeypatch.setenv("CS_CHECKPOINT_DB", str(tmp_path / "checkpoint.sqlite3"))
    monkeypatch.setenv("CS_RUNTIME_SETTINGS", str(tmp_path / "runtime-settings.json"))
    monkeypatch.setenv("CS_AUTH_MODE", "development")
    monkeypatch.delenv("CS_CAPABILITIES", raising=False)


@pytest.fixture
def client():
    return QdrantClient(":memory:")


@pytest.fixture
def registry():
    return build_registry()


@pytest.fixture
def tricky_registry():
    return build_registry(with_tricky=True)


@pytest.fixture
def pipeline(client, registry):
    return RagPipeline(registry, PipelineConfig(), client=client)


@pytest.fixture
def indexed(pipeline):
    pipeline.index([str(FIXTURE)])
    return pipeline
