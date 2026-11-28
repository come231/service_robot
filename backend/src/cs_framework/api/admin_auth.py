"""Minimal deployment-scoped administrator bearer authentication."""
import os
import secrets

from fastapi import HTTPException, Request


def configure_access(app) -> None:
    app.state.admin_token = os.environ.get("CS_ADMIN_TOKEN", "").strip()


def require_admin(request: Request) -> None:
    expected = getattr(request.app.state, "admin_token", "")
    if not expected:
        raise HTTPException(503, "管理接口未启用")
    authorization = request.headers.get("Authorization", "")
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(401, "需要管理员Bearer凭据", headers={"WWW-Authenticate": "Bearer"})
    if not secrets.compare_digest(parts[1].encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(403, "管理员凭据无效")
