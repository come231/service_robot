"""Declarative Skills and HTTP functions. No business concepts live here."""
from __future__ import annotations

import os
import tomllib
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .interfaces.types import SkillSpec
from .tools import FunctionRegistry, FunctionSpec, SkillRegistry, RESERVED_ARGUMENTS

PARAM_TYPES = {"string": str, "integer": int, "number": float, "boolean": bool}


def load_capabilities(path: str, functions: FunctionRegistry, skills: SkillRegistry, *, production=False):
    """Load a server-owned manifest; endpoints cannot be supplied by a visitor/model."""
    with Path(path).open("rb") as source:
        data = tomllib.load(source)
    for item in data.get("functions", []):
        endpoint = os.getenv(item.get("endpoint_env", ""), item["endpoint"])
        parsed = urlparse(endpoint)
        if parsed.scheme not in ("https", "http") or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError("Function endpoint must be an HTTP(S) URL without credentials")
        if production and parsed.scheme != "https":
            raise ValueError("Production HTTP functions require HTTPS; use a Python adapter for private transports")
        token_env = item.get("token_env", "")
        if token_env and not os.getenv(token_env):
            raise ValueError(f"Missing adapter credential environment variable: {token_env}")
        params = {key: PARAM_TYPES[value] for key, value in item.get("params", {}).items()}
        if set(params) & RESERVED_ARGUMENTS:
            raise ValueError("Identity fields must not be declared as model arguments")
        required = tuple(item.get("required", params.keys()))
        if not set(required) <= set(params):
            raise ValueError("Required fields must be declared in params")
        functions.register(FunctionSpec(name=item["name"], description=item["description"], params=params,
                                        required=required, sensitive=item.get("sensitive", False),
                                        revision=item.get("revision", "v1") + ":" + endpoint,
                                        handler=http_handler(endpoint, token_env, float(item.get("timeout_s", 10)))))
    for item in data.get("skills", []):
        skills.register(SkillSpec(name=item["name"], description=item["description"],
                                  functions=tuple(item.get("functions", [])),
                                  prompt_fragment=item.get("prompt_fragment", ""),
                                  triggers=tuple(item.get("triggers", []))))


def http_handler(endpoint: str, token_env: str = "", timeout_s: float = 10):
    if not 0 < timeout_s <= 60:
        raise ValueError("HTTP adapter timeout must be between 0 and 60 seconds")

    def invoke(*, __identity__: dict, **arguments):
        headers = {"Accept": "application/json"}
        if token_env:
            headers["Authorization"] = "Bearer " + os.environ[token_env]
        operation_id = __identity__.get("operation_id")
        if operation_id:
            headers["Idempotency-Key"] = operation_id
        with httpx.Client(timeout=timeout_s, follow_redirects=False, trust_env=False) as client:
            with client.stream("POST", endpoint, headers=headers,
                               json={"arguments": arguments, "identity": __identity__}) as response:
                if response.status_code != 200:
                    raise RuntimeError(f"Adapter returned HTTP {response.status_code}")
                raw = bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 1_048_576:
                        raise ValueError("Adapter response exceeds 1 MiB")
        import json
        result = json.loads(raw)
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            raise ValueError("Adapter must return an object with boolean ok and data/error")
        if not result["ok"]:
            raise RuntimeError("Adapter declined the operation")
        return result.get("data")

    return invoke
