"""Black-box HTTP acceptance against two running, separate processes."""
import json
import os
import uuid

import httpx


def parse(text):
    event = None
    result = []
    for line in text.splitlines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            result.append((event, json.loads(line[5:])))
    return result


def main():
    base = os.getenv("CS_ACCEPTANCE_URL", "http://127.0.0.1:8123").rstrip("/")
    admin = {"Authorization": "Bearer " + os.getenv("CS_ADMIN_KEY", "")}
    platform = {"Authorization": "Bearer " + os.getenv("CS_PLATFORM_KEY", "")}
    if not os.getenv("CS_ADMIN_KEY"):
        admin = {}
    if not os.getenv("CS_PLATFORM_KEY"):
        platform = {}
    with httpx.Client(base_url=base, timeout=60, trust_env=False) as client:
        def check(response):
            response.raise_for_status()
            return response.json()

        def chat(message, **kwargs):
            response = client.post("/api/chat", json={"message": message, **kwargs}, headers=visitor)
            response.raise_for_status()
            frames = parse(response.text)
            final = next(data for event, data in reversed(frames) if event == "done")
            return final, frames

        health = check(client.get("/api/health"))
        assert health["ok"], health
        token = check(client.post("/api/auth/token", json={"user_id": "visitor-demo"}, headers=platform))
        visitor = {"Authorization": "Bearer " + token["access_token"]}
        result, frames = chat("营业时间是什么？")
        assert result["stage"] == "answered" and result["citations"]
        print("PASS knowledge -> answer -> citations")
        tid = result["thread_id"]
        args = {"skill": "record_assistance", "function": "inspect_record", "arguments": {"record_id": "demo-001"}, "thread_id": tid}
        before, _ = chat("读取记录", **args)
        revision = before["data"]["revision"]
        print("PASS Skill -> HTTP adapter -> actual record")
        value = "accepted-" + uuid.uuid4().hex[:8]
        pending, _ = chat("提交修改", thread_id=tid, skill="record_assistance", function="change_record",
                          arguments={"record_id": "demo-001", "value": value})
        assert pending["stage"] == "confirmation"
        url = f"/api/admin/operations/{pending['operation_id']}/decision"
        for _ in range(2):
            approved = check(client.post(url, json={"approve": True}, headers=admin))
            assert approved["status"] == "succeeded", approved
        after, _ = chat("核实修改", **args)
        assert after["data"]["value"] == value and after["data"]["revision"] == revision + 1
        delivery = check(client.get(f"/api/threads/{tid}/messages", headers=visitor))
        assert delivery["messages"]
        print("PASS pending -> operator approval -> one write -> read-after-write -> visitor delivery")
        handoff, _ = chat("转人工", thread_id=tid)
        assert handoff["stage"] == "handoff"
        check(client.post("/api/handoff/resume", json={"thread_id": tid, "reply": "人工已处理"}, headers=admin))
        messages = check(client.get(f"/api/threads/{tid}/messages?after={delivery['cursor']}", headers=visitor))
        assert messages["status"] == "active" and messages["messages"][0]["content"] == "人工已处理"
        print("PASS handoff -> operator reply -> original visitor -> resume")
        assert check(client.get(f"/api/admin/audit/{tid}", headers=admin))
        print("PASS independent audit trail")
    print("All framework protocol acceptance checks passed.")


if __name__ == "__main__":
    main()
