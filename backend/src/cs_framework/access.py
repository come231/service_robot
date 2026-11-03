"""Authentication boundary. Platform credentials never belong in a browser."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass, field


@dataclass(repr=False)
class AccessSettings:
    mode: str = "development"
    signing_secret: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    admin_key: str = ""
    platform_key: str = ""
    origins: tuple[str, ...] = ("http://127.0.0.1:8124", "http://localhost:8124")

    def __post_init__(self):
        if self.mode not in ("development", "production"):
            raise ValueError("Authentication mode must be development or production")
        if self.secured:
            if min(map(len, (self.signing_secret, self.admin_key, self.platform_key))) < 32:
                raise ValueError("Production credentials require at least 32 characters")
            if self.admin_key == self.platform_key or "*" in self.origins:
                raise ValueError("Use distinct platform/admin keys and explicit origins")

    @classmethod
    def from_env(cls):
        settings = cls(mode=os.getenv("CS_AUTH_MODE", "development"),
                       signing_secret=os.getenv("CS_SIGNING_SECRET") or secrets.token_urlsafe(32),
                       admin_key=os.getenv("CS_ADMIN_KEY", ""),
                       platform_key=os.getenv("CS_PLATFORM_KEY", ""),
                       origins=tuple(x.strip() for x in os.getenv(
                           "CS_ALLOWED_ORIGINS", "http://127.0.0.1:8124,http://localhost:8124").split(",") if x.strip()))
        if settings.mode not in ("development", "production"):
            raise ValueError("CS_AUTH_MODE must be development or production")
        if settings.mode == "production":
            if not os.getenv("CS_SIGNING_SECRET") or min(map(len, (
                    settings.signing_secret, settings.admin_key, settings.platform_key))) < 32:
                raise ValueError("Production requires CS_SIGNING_SECRET, CS_ADMIN_KEY and CS_PLATFORM_KEY (32+ characters)")
            if settings.admin_key == settings.platform_key or "*" in settings.origins:
                raise ValueError("Use distinct platform/admin keys and explicit CORS origins")
        return settings

    @property
    def secured(self):
        return self.mode == "production"

    def check_key(self, token: str, role: str) -> bool:
        expected = self.admin_key if role == "admin" else self.platform_key
        return bool(expected) and hmac.compare_digest(token, expected)

    def issue(self, user_id: str, ttl: int = 900) -> dict:
        payload = {"sub": user_id, "exp": int(time.time()) + ttl, "aud": "cs-visitor"}
        body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
        signature = hmac.new(self.signing_secret.encode(), body.encode(), hashlib.sha256).hexdigest()
        return {"access_token": body + "." + signature, "token_type": "bearer", "expires_at": payload["exp"]}

    def verify(self, token: str) -> dict:
        try:
            if len(token) > 8192:
                raise ValueError()
            body, signature = token.split(".")
            expected = hmac.new(self.signing_secret.encode(), body.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature, expected):
                raise ValueError()
            payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            if payload["aud"] != "cs-visitor" or payload["exp"] <= time.time():
                raise ValueError()
            if not isinstance(payload["sub"], str) or not payload["sub"]:
                raise ValueError()
            return {"user_id": payload["sub"]}
        except (ValueError, KeyError, TypeError):
            raise ValueError("Invalid or expired visitor token") from None
