"""uvicorn 入口：  PYTHONPATH=src uvicorn app:app --reload"""

from cs_framework.api.app import build_app

app = build_app()
