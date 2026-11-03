"""Operator CLI for a headless framework deployment."""
import argparse
import json
import os

import httpx


def main():
    parser = argparse.ArgumentParser(description="Framework operator console (requires CS_ADMIN_KEY in production)")
    parser.add_argument("action", choices=["queue", "approve", "reject", "reply", "resolve-success", "resolve-failure"])
    parser.add_argument("identifier", nargs="?")
    parser.add_argument("--text")
    parser.add_argument("--url", default=os.getenv("CS_OPERATOR_URL", "http://127.0.0.1:8123"))
    args = parser.parse_args()
    if args.action != "queue" and not args.identifier:
        parser.error("identifier is required")
    if args.action in ("reply", "resolve-success", "resolve-failure") and not args.text:
        parser.error("--text is required")
    secret = os.getenv("CS_ADMIN_KEY")
    headers = {"Authorization": "Bearer " + secret} if secret else {}
    with httpx.Client(base_url=args.url.rstrip("/"), headers=headers, timeout=75, trust_env=False) as client:
        if args.action == "queue":
            responses = {"handoffs": client.get("/api/admin/handoffs"), "operations": client.get("/api/admin/operations")}
            for response in responses.values():
                response.raise_for_status()
            result = {k: v.json() for k, v in responses.items()}
        else:
            if args.action == "reply":
                response = client.post("/api/handoff/resume", json={"thread_id": args.identifier, "reply": args.text})
            elif args.action.startswith("resolve-"):
                response = client.post(f"/api/admin/operations/{args.identifier}/resolve", json={"succeeded": args.action == "resolve-success", "note": args.text})
            else:
                response = client.post(f"/api/admin/operations/{args.identifier}/decision", json={"approve": args.action == "approve"})
            response.raise_for_status()
            result = response.json()
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
