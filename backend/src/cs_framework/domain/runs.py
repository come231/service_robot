"""Run metadata contracts; identity scopes must come from a trusted caller."""
from dataclasses import dataclass, field
import json
import re


def identifier(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', value):
        raise ValueError('Identifier must contain 1..128 ASCII identifier characters')
    return value


def json_object(value: dict) -> str:
    if not isinstance(value, dict):
        raise ValueError('Expected a JSON object')

    def validate_node(node):
        if isinstance(node, dict):
            for key, child in node.items():
                if not isinstance(key, str):
                    raise ValueError('JSON object keys must be strings')
                validate_node(child)
        elif isinstance(node, list):
            for child in node:
                validate_node(child)
        elif node is not None and not isinstance(node, (str, int, float, bool)):
            raise ValueError('Expected JSON values without implicit conversion')

    try:
        validate_node(value)
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
        if len(encoded.encode('utf-8')) > 32768:
            raise ValueError('JSON object exceeds 32768 bytes')
        return encoded
    except (TypeError, OverflowError, RecursionError, UnicodeError) as exc:
        raise ValueError('Invalid JSON object') from exc


@dataclass(frozen=True)
class RunScope:
    project_id: str
    assistant_id: str
    subject_id: str
    conversation_id: str

    def __post_init__(self):
        for value in self.values():
            identifier(value)

    def values(self) -> tuple[str, str, str, str]:
        return self.project_id, self.assistant_id, self.subject_id, self.conversation_id


@dataclass(frozen=True)
class RunRequest:
    message: str
    runtime_key: str
    context: dict = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.message, str) or not self.message.strip() or len(self.message) > 16000:
            raise ValueError('Message must contain 1..16000 characters')
        identifier(self.runtime_key)
        json_object(self.context)


@dataclass(frozen=True)
class RunRecord:
    id: str
    scope: RunScope
    request: RunRequest
    status: str
    version: int
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class RunEvent:
    id: str
    run_id: str
    seq: int
    event_type: str
    payload: dict
    created_at: str


class RunNotFound(LookupError):
    """Missing or out-of-scope run; deliberately indistinguishable."""


class RunConflict(RuntimeError):
    """Idempotency input or optimistic version conflict."""


class InvalidTransition(ValueError):
    """The requested operation is not permitted by the run lifecycle."""
