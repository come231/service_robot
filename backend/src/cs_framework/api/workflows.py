"""Framework-owned sessions, operator decisions and human reply delivery."""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..runtime import WorkflowConflict

router = APIRouter()


class TokenRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=200)
    ttl: int = Field(default=900, ge=60, le=3600)


@router.post("/api/auth/token")
def issue_token(body: TokenRequest, request: Request):
    return request.app.state.access.issue(body.user_id, body.ttl)


def owned_thread(request: Request, thread_id: str):
    store = request.app.state.workflows
    thread = store.thread(thread_id)
    if not thread or thread["user_id"] != request.state.identity["user_id"]:
        raise HTTPException(404, "Session not found")
    return thread


@router.get("/api/threads/{thread_id}/messages")
def messages(thread_id: str, request: Request, after: int = Query(0, ge=0)):
    thread = owned_thread(request, thread_id)
    items = request.app.state.workflows.deliveries(thread_id, after)
    return {"status": thread["status"], "messages": items,
            "cursor": items[-1]["id"] if items else after}


@router.get("/api/admin/handoffs")
def handoffs(request: Request):
    return request.app.state.workflows.handoffs()


@router.get("/api/admin/operations")
def operations(request: Request):
    return request.app.state.workflows.operations()


class Decision(BaseModel):
    approve: bool


@router.post("/api/admin/operations/{operation_id}/decision")
def decide(operation_id: str, body: Decision, request: Request):
    app = request.app
    store = app.state.workflows
    operation = store.operation(operation_id)
    if not operation:
        raise HTTPException(404, "Operation not found")
    try:
        lease = store.acquire(operation["thread_id"])
    except WorkflowConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    try:
        if body.approve and operation["status"] == "pending":
            try:
                current_fingerprint = app.state.functions.fingerprint(operation["name"])
            except KeyError:
                current_fingerprint = None
            if current_fingerprint != operation["identity"].get("_function_fingerprint"):
                raise HTTPException(409, "Function changed since review was requested; reject and submit a new request")
        if not store.claim_operation(operation_id, body.approve):
            return store.operation(operation_id)
        if body.approve:
            identity = dict(operation["identity"], operation_id=operation_id)
            identity.pop("_function_fingerprint", None)
            result = app.state.gateway.invoke(operation["name"], operation["arguments"],
                                              identity=identity, confirmed=True)
            status = "succeeded" if result.ok else "unknown"
            outcome = {"ok": result.ok, "data": result.output if result.ok else None}
            text = ("操作执行成功：" + json.dumps(result.output, ensure_ascii=False)) if result.ok else (
                "操作结果待核实，请由人工向外部系统确认；系统不会自动重试。")
        else:
            status, outcome, text = "rejected", {"ok": False}, "人工已拒绝本次操作，未执行。"
        store.finish_operation(operation_id, status, outcome)
        store.set_status(operation["thread_id"], "handoff" if status == "unknown" else "active")
        app.state.pipeline.memory.append(operation["thread_id"], "agent", text)
        store.publish(operation["thread_id"], "agent", text)
        if hasattr(app.state.pipeline.memory, "record_event"):
            app.state.pipeline.memory.record_event(operation["thread_id"], "operation_decision",
                                                  operation_id=operation_id, status=status)
        return store.operation(operation_id)
    finally:
        store.release(operation["thread_id"], lease)


class Resolution(BaseModel):
    succeeded: bool
    note: str = Field(min_length=1, max_length=4000)


@router.post("/api/admin/operations/{operation_id}/resolve")
def resolve(operation_id: str, body: Resolution, request: Request):
    """Record an externally verified outcome after an ambiguous/crashed execution.

    This endpoint NEVER invokes the external function again.
    """
    store = request.app.state.workflows
    operation = store.operation(operation_id)
    if not operation:
        raise HTTPException(404, "Operation not found")
    try:
        lease = store.acquire(operation["thread_id"])
    except WorkflowConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    try:
        operation = store.operation(operation_id)
        if operation["status"] not in ("unknown", "executing"):
            raise HTTPException(409, "Only an uncertain operation can be reconciled")
        store.finish_operation(operation_id, "succeeded" if body.succeeded else "failed",
                               {"verified_by_operator": True, "note": body.note})
        store.set_status(operation["thread_id"], "active")
        text = "人工核实结果：" + body.note
        request.app.state.pipeline.memory.append(operation["thread_id"], "agent", text)
        store.publish(operation["thread_id"], "agent", text)
        return store.operation(operation_id)
    finally:
        store.release(operation["thread_id"], lease)
