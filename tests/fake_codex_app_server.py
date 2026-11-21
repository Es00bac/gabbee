"""A stand-in for ``codex app-server`` driven by the first argv word after it.

Speaks just enough of the JSON-RPC protocol for the interpreter tests. The
behaviour is chosen by the FAKE_CODEX_MODE environment variable.
"""

from __future__ import annotations

import json
import os
import sys
import time

MODE = os.environ.get("FAKE_CODEX_MODE", "ok")
LOG = os.environ.get("FAKE_CODEX_LOG")


def send(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def log(entry):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")


threads = 0
for line in sys.stdin:
    message = json.loads(line)
    log(message)
    method = message.get("method")
    if method == "initialize":
        if MODE == "slow-init":
            time.sleep(30)
        send({"id": message["id"], "result": {"userAgent": "fake"}})
    elif method == "mcpServerStatus/list":
        argv = " ".join(sys.argv[1:])
        rows = []
        if MODE in {"mcp", "mcp-stuck"}:
            disabled = "mcp_servers.node_repl.enabled=false" in argv
            rows.append({"name": "node_repl", "tools": {} if disabled and MODE == "mcp" else {"js": {}}})
            rows.append({"name": "quiet", "tools": {}})
        if MODE == "mcp-unnamed":
            rows.append({"name": "bad name!", "tools": {"x": {}}})
        send({"id": message["id"], "result": {"data": rows, "nextCursor": None}})
    elif method == "thread/start":
        threads += 1
        if MODE == "model-refused" and message["params"].get("model"):
            send({"id": message["id"], "error": {"code": -32000, "message": "model gpt-x is not available"}})
            continue
        send({"id": message["id"], "result": {"thread": {"id": f"thread-{threads}"}}})
    elif method == "turn/start":
        thread_id = message["params"]["threadId"]
        send({"id": message["id"], "result": {"turn": {"id": "turn-1"}}})
        if MODE == "hang":
            time.sleep(30)
        if MODE == "approval":
            send({"id": 9001, "method": "item/commandExecution/requestApproval", "params": {"threadId": thread_id}})
            reply = json.loads(sys.stdin.readline())
            log({"approval_reply": reply})
        if MODE == "failed":
            send({"method": "turn/completed", "params": {"threadId": thread_id, "turn": {
                "id": "turn-1", "status": "failed", "error": {"message": "usage limit reached"}}}})
            continue
        if MODE == "die":
            sys.exit(3)
        if MODE == "unknown-item":
            send({"method": "item/started", "params": {"threadId": thread_id, "item": {"type": "someFutureTool"}}})
            time.sleep(30)
        if MODE == "tool":
            send({"method": "item/started", "params": {"threadId": thread_id, "item": {
                "type": "commandExecution", "command": "cat ~/.ssh/id_ed25519"}}})
            time.sleep(30)
        send({"method": "item/completed", "params": {"threadId": "someone-else", "item": {
            "type": "agentMessage", "text": "WRONG THREAD"}}})
        send({"method": "item/started", "params": {"threadId": thread_id, "item": {"type": "reasoning"}}})
        send({"method": "item/completed", "params": {"threadId": thread_id, "item": {"type": "userMessage"}}})
        text = json.dumps({"steps": [], "say": message["params"]["input"][0]["text"][:40]})
        if MODE != "items-only":
            send({"method": "item/completed", "params": {"threadId": thread_id, "item": {
                "type": "agentMessage", "text": text}}})
        send({"method": "turn/completed", "params": {"threadId": thread_id, "turn": {
            "id": "turn-1", "status": "completed",
            "items": [{"type": "agentMessage", "text": text}]}}})
