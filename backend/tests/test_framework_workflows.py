"""Closed-loop acceptance of framework contracts without a real business platform."""
import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cs_framework.access import AccessSettings
from cs_framework.api.app import build_app
from cs_framework.capabilities import http_handler, load_capabilities
from cs_framework.compat.lc import Document
from cs_framework.interfaces.types import SkillSpec
from cs_framework.pipeline import PipelineConfig, RagPipeline
from cs_framework.profiles import build_registry, build_stack
from cs_framework.prompts import PromptLoader
from cs_framework.runtime import WorkflowStore
from cs_framework.tools import FunctionRegistry, FunctionSpec, SkillRegistry
from tests.conftest import FIXTURE
from tests.test_api import parse_sse, _offline_model_config


def configured_app(tmp_path, *, handler=None, secure=False):
    functions = FunctionRegistry()
    functions.register(FunctionSpec("inspect_record", "Read a record", {"record_id": str}, ("record_id",),
                                    handler=handler or (lambda **kw: {"id": kw["record_id"], "viewer": kw["__identity__"]["user_id"]})))
    functions.register(FunctionSpec("change_record", "Request a change", {"record_id": str}, ("record_id",),
                                    sensitive=True, handler=handler or (lambda **kw: {"accepted": kw["record_id"]})))
    skills = SkillRegistry(functions)
    skills.register(SkillSpec("records", "Record capabilities", ("inspect_record", "change_record"),
                              "Only report external results", ("查记录",)))
    access = AccessSettings(mode="production" if secure else "development", signing_secret="s" * 40,
                            admin_key="a" * 40, platform_key="p" * 40)
    app = build_app(kb_path=str(FIXTURE), force_placeholders=True, vectorstore_kind="memory",
                    checkpointer_kind="memory", model_config=_offline_model_config(),
                    functions=functions, skills=skills, access=access)
    return app


def command(function="inspect_record", **extra):
    return dict(message="执行能力", skill="records", function=function, arguments={"record_id": "R1"}, **extra)


def test_admin_console_rag_update_and_labeled_evaluation(tmp_path):
    app = configured_app(tmp_path)
    with TestClient(app) as client:
        page = client.get("/admin/")
        assert page.status_code == 200 and "智能客服运营台" in page.text
        config = client.get("/api/admin/rag").json()
        assert {"fixed_size", "sentence", "markdown_heading"} <= set(config["available"]["splitter"])
        updated = client.put("/api/admin/rag", json={
            "splitter": "markdown_heading", "chunk_size": 180, "chunk_overlap": 20,
            "retriever": "hybrid", "retriever_mode": "hybrid", "top_k": 8,
            "reranker": "dedup", "rerank_k": 3, "min_score": None,
        })
        assert updated.status_code == 200, updated.text
        assert updated.json()["runtime"]["splitter"] == "markdown_heading"
        evaluation = client.post("/api/admin/rag/evaluate", json={
            "top_k": 5,
            "cases": [{"query": "营业时间", "expected_sources": ["faq.md"]}],
        })
        assert evaluation.status_code == 200
        assert evaluation.json()["recall_at_k"] == 100.0
        dashboard = client.get("/api/admin/dashboard").json()
        assert dashboard["latest_evaluation"]["recall_at_k"] == 100.0


def done(response):
    assert response.status_code == 200, response.text
    return next(data for event, data in reversed(parse_sse(response.text)) if event == "done")


def test_read_skill_executes_without_knowledge_hit_and_injects_identity(tmp_path):
    app = configured_app(tmp_path)
    with TestClient(app) as client:
        payload = command()
        payload["arguments"]["user_id"] = "forged"
        response = client.post("/api/chat", json=payload)
        assert done(response)["data"] == {"id": "R1", "viewer": "development-visitor"}
        assert any(e.kind == "identity_spoofing" for e in app.state.gateway.security_events)
        assert client.get("/api/admin/audit/" + done(response)["thread_id"]).json()


def test_sensitive_operation_is_durable_reviewed_once_and_delivered(tmp_path):
    calls = []
    app = configured_app(tmp_path, handler=lambda **kw: calls.append(kw) or {"changed": True})
    with TestClient(app) as client:
        result = done(client.post("/api/chat", json=command("change_record")))
        operation_id, thread_id = result["operation_id"], result["thread_id"]
        assert calls == [] and result["stage"] == "confirmation"
        assert WorkflowStore(app.state.workflows.path).operation(operation_id)["status"] == "pending"
        for _ in range(2):
            approved = client.post(f"/api/admin/operations/{operation_id}/decision", json={"approve": True})
            assert approved.json()["status"] == "succeeded"
        assert len(calls) == 1
        assert calls[0]["__identity__"]["operation_id"] == operation_id
        messages = client.get(f"/api/threads/{thread_id}/messages").json()
        assert messages["status"] == "active" and len(messages["messages"]) == 1
        assert not client.get(f"/api/threads/{thread_id}/messages?after={messages['cursor']}").json()["messages"]


def test_rejection_never_executes_and_blocked_thread_cannot_start_other_action(tmp_path):
    calls = []
    app = configured_app(tmp_path, handler=lambda **kw: calls.append(kw))
    with TestClient(app) as client:
        result = done(client.post("/api/chat", json=command("change_record")))
        assert done(client.post("/api/chat", json=command(thread_id=result["thread_id"])))["stage"] == "handoff"
        response = client.post(f"/api/admin/operations/{result['operation_id']}/decision", json={"approve": False})
        assert response.json()["status"] == "rejected" and calls == []


def test_uncertain_write_requires_external_reconciliation_and_is_never_retried(tmp_path):
    calls = []
    def handler(**kwargs):
        calls.append(kwargs)
        raise TimeoutError("External response lost after commit")
    app = configured_app(tmp_path, handler=handler)
    with TestClient(app) as client:
        result = done(client.post("/api/chat", json=command("change_record")))
        url = f"/api/admin/operations/{result['operation_id']}"
        assert client.post(url + "/decision", json={"approve": True}).json()["status"] == "unknown"
        client.post(url + "/decision", json={"approve": True})
        assert len(calls) == 1
        response = client.post(url + "/resolve", json={"succeeded": True, "note": "Adapter verified the transaction"})
        assert response.json()["status"] == "succeeded" and len(calls) == 1


def test_human_reply_reaches_original_visitor_and_conversation_continues(tmp_path):
    app = configured_app(tmp_path)
    with TestClient(app) as client:
        result = done(client.post("/api/chat", json={"message": "转人工"}))
        tid = result["thread_id"]
        assert client.get("/api/admin/handoffs").json()[0]["thread_id"] == tid
        assert client.post("/api/handoff/resume", json={"thread_id": tid, "reply": "人工回复内容"}).status_code == 200
        assert client.get(f"/api/threads/{tid}/messages").json()["messages"][0]["content"] == "人工回复内容"
        assert done(client.post("/api/chat", json=command(thread_id=tid)))["stage"] == "answered"
        assert client.post("/api/handoff/resume", json={"thread_id": tid, "reply": "重复回复"}).status_code == 409


def test_secure_roles_tokens_and_session_ownership(tmp_path):
    app = configured_app(tmp_path, secure=True)
    with TestClient(app) as client:
        assert client.get("/admin/").status_code == 200
        assert client.get("/api/admin/dashboard").status_code == 401
        assert client.post("/api/chat", json={"message": "hello"}).status_code == 401
        assert client.post("/api/auth/token", json={"user_id": "alice"}).status_code == 401
        token_response = client.post("/api/auth/token", json={"user_id": "alice"}, headers={"Authorization": "Bearer " + "p" * 40})
        headers = {"Authorization": "Bearer " + token_response.json()["access_token"]}
        tid = done(client.post("/api/chat", json=command(), headers=headers))["thread_id"]
        assert client.get("/api/admin/sessions", headers=headers).status_code == 401
        other = {"Authorization": "Bearer " + app.state.access.issue("bob")["access_token"]}
        assert client.get(f"/api/threads/{tid}/messages", headers=other).status_code == 404
        assert client.post("/api/chat", json=command(thread_id=tid), headers=other).status_code == 404
        assert client.get("/api/admin/sessions", headers={"Authorization": "Bearer " + "a" * 40}).status_code == 200
        expired = app.state.access.issue("alice", ttl=-1)["access_token"]
        assert client.post("/api/chat", json=command(), headers={"Authorization": "Bearer " + expired}).status_code == 401
        assert client.post("/api/chat", json=command(), headers={"Authorization": "Bearer " + "a" * 40}).status_code == 401


def test_mounted_app_auth_uses_subapplication_path(tmp_path):
    cs = configured_app(tmp_path, secure=True)
    parent = FastAPI()
    parent.mount("/support", cs)
    with TestClient(parent) as client:
        visitor = {"Authorization": "Bearer " + cs.state.access.issue("alice")["access_token"]}
        assert done(client.post("/support/api/chat", json=command(), headers=visitor))["stage"] == "answered"


def test_skill_scope_unknown_arguments_missing_parameters_and_type_checks(tmp_path):
    app = configured_app(tmp_path)
    with TestClient(app) as client:
        for patch in ({"function": "unknown"}, {"arguments": {"record_id": 7}},
                      {"arguments": {}}, {"arguments": {"record_id": "R", "extra": True}}, {"skill": "missing"}):
            assert done(client.post("/api/chat", json=dict(command(), **patch)))["stage"] == "refused"
        assert client.post("/api/chat", json=dict(command(), user_id="forged")).status_code == 422
    assert app.state.gateway.functions.names() == ["change_record", "inspect_record"]


def test_planner_selected_skill_is_executed_and_missing_input_does_not_execute(tmp_path):
    app = configured_app(tmp_path)
    class Planner:
        def plan_tools(self, messages, tools):
            assert tools[0]["function"]["name"] == "inspect_record"
            return [{"name": "inspect_record", "arguments": {"record_id": "AUTO"}}]
    app.state.pipeline.llm = Planner()
    with TestClient(app) as client:
        assert done(client.post("/api/chat", json={"message": "查记录 AUTO"}))["data"]["id"] == "AUTO"
        app.state.pipeline.llm.plan_tools = lambda *args: []
        waiting = done(client.post("/api/chat", json={"message": "查记录"}))
        assert waiting["stage"] == "needs_input"
        app.state.pipeline.llm.plan_tools = lambda *args: [{"name": "inspect_record", "arguments": {"record_id": "FOLLOWUP"}}]
        followup = done(client.post("/api/chat", json={"message": "编号是 FOLLOWUP", "thread_id": waiting["thread_id"]}))
        assert followup["data"]["id"] == "FOLLOWUP"


def test_session_lease_prevents_concurrent_calls(tmp_path):
    app = configured_app(tmp_path)
    store = app.state.workflows
    store.bind("busy", "development-visitor")
    lease = store.acquire("busy")
    with TestClient(app) as client:
        assert client.post("/api/chat", json=command(thread_id="busy")).status_code == 409
    store.release("busy", lease)


def test_rag_config_is_applied_and_history_is_used(tmp_path):
    stack = build_stack(model_config=_offline_model_config(), force_placeholders=True, vectorstore_kind="memory")
    pipeline = stack.pipeline()
    assert pipeline.retriever.top_k == 5 and pipeline.reranker.top_n == 3
    pipeline.index([str(FIXTURE)])
    graph_app = build_app(pipeline_instance=pipeline, kb_path=str(FIXTURE), checkpointer_kind="memory")
    with TestClient(graph_app) as client:
        tid = done(client.post("/api/chat", json={"message": "我叫测试用户"}))["thread_id"]
        client.post("/api/chat", json={"message": "刚才我叫什么？", "thread_id": tid})
        snapshot = graph_app.state.graph.get_state({"configurable": {"thread_id": tid}})
        assert "我叫测试用户" in snapshot.values["prompt"]


def test_index_snapshot_removes_deleted_chunks_and_keeps_prior_index_on_embedding_failure(tmp_path):
    pipeline = RagPipeline(build_registry(with_models=False), PipelineConfig(vectorstore="memory"))
    kb = tmp_path / "kb"
    kb.mkdir()
    (kb / "one.md").write_text("保留内容", encoding="utf-8")
    (kb / "two.md").write_text("删除内容", encoding="utf-8")
    pipeline.index([str(kb)])
    assert pipeline.store.count() == 2
    (kb / "two.md").unlink()
    pipeline.index([str(kb)])
    assert pipeline.store.count() == 1
    class BadEmbedder:
        def embed_documents(self, texts):
            raise TimeoutError()
    pipeline.retriever._embedder = BadEmbedder()
    with pytest.raises(TimeoutError):
        pipeline.index([str(kb)], recreate=True)
    assert pipeline.store.count() == 1


def test_prompt_update_is_valid_atomic_and_reaches_running_pipeline(tmp_path):
    prompt_path = tmp_path / "prompts.toml"
    prompt_path.write_text('[default]\nsystem = """old\nmultiline"""\nuser = "<context>{context}</context>{question}"\n', encoding="utf-8")
    app = configured_app(tmp_path)
    loader = PromptLoader(str(prompt_path))
    loader.load()
    app.state.prompt_loader = app.state.pipeline._prompt_loader = loader
    with TestClient(app) as client:
        response = client.put("/api/admin/prompts", json={"section": "default", "key": "system", "value": 'new\n"quotes"'})
        assert response.status_code == 200
        assert app.state.pipeline._prompt_loader.format_system() == 'new\n"quotes"'
        before = prompt_path.read_text(encoding="utf-8")
        assert client.put("/api/admin/prompts", json={"section": "default", "key": "user", "value": "{bad_variable}"}).status_code == 422
        assert prompt_path.read_text(encoding="utf-8") == before
        result = client.post("/api/admin/reload").json()
        assert result["prompts_applied"] and not result["models_applied"]
        assert app.state.prompt_loader is app.state.pipeline._prompt_loader


def test_index_path_cannot_escape_knowledge_root(tmp_path):
    app = configured_app(tmp_path)
    with TestClient(app) as client:
        assert client.post("/api/admin/knowledge/index", json={"path": str(tmp_path)}).status_code == 403


@contextmanager
def adapter_server():
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((body, self.headers.get("Idempotency-Key"), self.headers.get("Authorization")))
            raw = json.dumps({"ok": True, "data": {"remote": body["arguments"]["record_id"]}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/execute", calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_http_manifest_runs_a_real_http_call_and_propagates_idempotency(tmp_path, monkeypatch):
    monkeypatch.setenv("ADAPTER_SECRET", "adapter-secret")
    with adapter_server() as (endpoint, calls):
        manifest = tmp_path / "capabilities.toml"
        manifest.write_text(f'''[[functions]]
name = "remote_change"
description = "Remote operation"
endpoint = "{endpoint}"
token_env = "ADAPTER_SECRET"
sensitive = true
params = {{record_id = "string"}}
[[skills]]
name = "remote"
description = "Remote Skill"
functions = ["remote_change"]
''', encoding="utf-8")
        app = build_app(kb_path=str(FIXTURE), force_placeholders=True, vectorstore_kind="memory",
                        checkpointer_kind="memory", model_config=_offline_model_config(), capability_path=str(manifest))
        with TestClient(app) as client:
            result = done(client.post("/api/chat", json={"message": "提交操作", "skill": "remote", "function": "remote_change", "arguments": {"record_id": "REMOTE"}}))
            assert calls == []
            approved = client.post(f"/api/admin/operations/{result['operation_id']}/decision", json={"approve": True}).json()
            assert approved["status"] == "succeeded"
            assert calls[0][0]["identity"]["user_id"] == "development-visitor"
            assert calls[0][1] == result["operation_id"]
            assert calls[0][2] == "Bearer adapter-secret"


def test_production_rejects_insecure_configuration_and_tampered_tokens():
    with pytest.raises(ValueError):
        AccessSettings(mode="production")
    access = AccessSettings()
    with pytest.raises(ValueError):
        access.verify(access.issue("alice")["access_token"] + "tampered")


def test_native_model_tool_planning_uses_actual_http_protocol():
    from tests.fake_provider import FakeProvider
    from cs_framework.impl.llm_openai import OpenAIChatModel
    with FakeProvider() as provider:
        provider.tool_calls = [{"id": "call-1", "type": "function", "function": {
            "name": "inspect_record", "arguments": '{"record_id":"NATIVE"}'}}]
        model = OpenAIChatModel(base_url=provider.base_url, api_key="test-key", model="fake-model")
        functions = FunctionRegistry()
        functions.register(FunctionSpec("inspect_record", "read", {"record_id": str}, ("record_id",)))
        result = model.plan_tools([{"role": "user", "content": "查记录 NATIVE"}], functions.schemas(("inspect_record",)))
        assert result == [{"name": "inspect_record", "arguments": {"record_id": "NATIVE"}}]
        assert provider.requests[0]["body"]["tools"][0]["function"]["parameters"]["additionalProperties"] is False


def test_modified_function_cannot_execute_an_old_pending_approval(tmp_path):
    app = configured_app(tmp_path)
    with TestClient(app) as client:
        result = done(client.post("/api/chat", json=command("change_record")))
        app.state.functions.register(FunctionSpec("change_record", "Changed implementation", {"record_id": str},
                                                  ("record_id",), sensitive=True, revision="v2"))
        url = f"/api/admin/operations/{result['operation_id']}/decision"
        assert client.post(url, json={"approve": True}).status_code == 409
        assert client.post(url, json={"approve": False}).json()["status"] == "rejected"


def test_langchain_tools_receive_server_identity_in_runnable_config():
    from cs_framework.compat.lc import BaseTool, BaseModel, RunnableConfig
    from cs_framework.tools import LocalToolGateway
    class Args(BaseModel):
        record_id: str
    class Tool(BaseTool):
        name: str = "identity_aware"
        description: str = "Identity aware tool"
        args_schema: type[BaseModel] = Args
        def _run(self, record_id: str, config: RunnableConfig):
            return config["configurable"]["identity"]["user_id"]
    functions = FunctionRegistry()
    functions.register_tool(Tool())
    result = LocalToolGateway(functions).invoke("identity_aware", {"record_id": "R"}, identity={"user_id": "trusted"})
    assert result.ok and result.output == "trusted"


def test_visitor_can_cancel_unexecuted_operation_without_executing_it(tmp_path):
    calls = []
    app = configured_app(tmp_path, handler=lambda **kw: calls.append(kw))
    with TestClient(app) as client:
        pending = done(client.post("/api/chat", json=command("change_record")))
        cancelled = done(client.post("/api/chat", json={"message": "取消", "thread_id": pending["thread_id"]}))
        assert cancelled["stage"] == "cancelled"
        approved = client.post(f"/api/admin/operations/{pending['operation_id']}/decision", json={"approve": True}).json()
        assert approved["status"] == "cancelled" and calls == []
