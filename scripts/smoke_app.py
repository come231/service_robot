"""Packaged offline factory; deliberately separate from the production app entry."""
import os
from pathlib import Path


def create_app():
    from cs_framework.api.app import build_app
    from cs_framework.pipeline import PipelineConfig
    from cs_framework.profiles import build_registry

    package = Path(__file__).resolve().parents[1]
    kb = package / "backend/evals/fixtures/kb"
    if os.environ.get("QUALITY_EMPTY_KB") == "1":
        kb = package / "missing-kb"
    app = build_app(kb_path=str(kb),
                    registry=build_registry(with_models=False),
                    config=PipelineConfig(vectorstore="memory", memory="sqlite"),
                    checkpointer_kind="sqlite")

    @app.get("/__quality__/ready")
    def ready():
        return {"nonce": os.environ["QUALITY_NONCE"], "profile": "offline-smoke"}

    return app
