"""Offline host assembly for the protocol fixture; no real business platform."""
import os
from pathlib import Path

from cs_framework.api.app import build_app

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CS_ADAPTER_TOKEN", "local-protocol-fixture")


def create_app():
    return build_app(kb_path=str(ROOT / "evals" / "fixtures" / "kb"),
                     force_placeholders=True, vectorstore_kind="memory",
                     capability_path=str(Path(__file__).with_name("capabilities.toml")))
