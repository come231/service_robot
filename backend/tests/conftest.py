from __future__ import annotations

from pathlib import Path

import pytest
from qdrant_client import QdrantClient

from cs_framework.pipeline import PipelineConfig, RagPipeline
from cs_framework.profiles import build_registry

FIXTURE = Path(__file__).parent / "fixtures" / "toy_kb"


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
