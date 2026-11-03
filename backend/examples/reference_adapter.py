"""A separate, stdlib-only protocol fixture; deliberately imports NO framework.

This is a substitute for an external platform, not an implementation in the core.
"""
import hashlib
import hmac
import json
import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def create_server(host="127.0.0.1", port=8099, *, db_path="adapter_fixture.sqlite3", token=None):
    token = token or os.getenv("CS_ADAPTER_TOKEN", "local-protocol-fixture")
    with sqlite3.connect(db_path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY,owner TEXT,value TEXT,revision INTEGER);
            CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY,fingerprint TEXT,result TEXT);
            INSERT OR IGNORE INTO records VALUES('demo-001','visitor-demo','initial',0);
        """)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, body, status=200):
            raw = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + token):
                return self.respond({"ok": False, "error": {"code": "unauthorized"}}, 401)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 65536:
                    raise ValueError()
                body = json.loads(self.rfile.read(length))
                arguments, identity = body["arguments"], body["identity"]
                record_id = arguments["record_id"]
                with sqlite3.connect(db_path, timeout=10) as db:
                    db.execute("BEGIN IMMEDIATE")
                    row = db.execute("SELECT value,revision FROM records WHERE id=? AND owner=?",
                                     (record_id, identity["user_id"])).fetchone()
                    if not row:
                        return self.respond({"ok": False, "error": {"code": "not_found"}})
                    if self.path == "/inspect":
                        result = {"record_id": record_id, "value": row[0], "revision": row[1]}
                    elif self.path == "/change":
                        operation_id = identity["operation_id"]
                        if self.headers.get("Idempotency-Key") != operation_id:
                            raise ValueError()
                        value = arguments["value"]
                        fingerprint = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
                        receipt = db.execute("SELECT fingerprint,result FROM receipts WHERE id=?", (operation_id,)).fetchone()
                        if receipt:
                            if receipt[0] != fingerprint:
                                return self.respond({"ok": False, "error": {"code": "idempotency_conflict"}}, 409)
                            return self.respond({"ok": True, "data": json.loads(receipt[1])})
                        result = {"record_id": record_id, "value": value, "revision": row[1] + 1}
                        db.execute("UPDATE records SET value=?,revision=? WHERE id=?", (value, row[1] + 1, record_id))
                        db.execute("INSERT INTO receipts VALUES(?,?,?)", (operation_id, fingerprint, json.dumps(result)))
                    else:
                        return self.respond({"ok": False, "error": {"code": "not_found"}}, 404)
                return self.respond({"ok": True, "data": result})
            except (ValueError, KeyError, TypeError):
                return self.respond({"ok": False, "error": {"code": "invalid_request"}}, 400)

    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    server = create_server(port=int(os.getenv("CS_ADAPTER_PORT", "8099")),
                           db_path=os.getenv("CS_ADAPTER_DB", "adapter_fixture.sqlite3"))
    print(f"Independent protocol fixture: http://127.0.0.1:{server.server_port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
