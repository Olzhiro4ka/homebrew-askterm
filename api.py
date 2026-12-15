"""Small loopback-only chat API. No command execution or tools."""
from contextlib import closing
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import secrets
import select
import socket
import time
import uuid

import engine


class Handler(BaseHTTPRequestHandler):
    server_version = "AskTerm"
    sys_version = ""
    timeout = 30

    def log_message(self, fmt, *args):
        # Do not log prompts, headers, request targets, or tokens.
        pass

    def send_json(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        actual = self.headers.get("Authorization", "").encode()
        expected = ("Bearer " + self.server.token).encode()
        if not hmac.compare_digest(actual, expected):
            self.send_json(401, {"error": {"message": "A bearer token is required"}})
            return False
        return True

    def disconnected(self):
        # Check for EOF during prefill and non-streaming requests, when no
        # response writes are available to detect a disconnected client.
        try:
            ready, _, _ = select.select([self.connection], [], [], 0)
            return bool(ready) and not self.connection.recv(1, socket.MSG_PEEK)
        except (BlockingIOError, InterruptedError):
            return False
        except OSError:
            return True

    def do_GET(self):
        if not self.authorized():
            return
        if self.path != "/v1/models":
            return self.send_json(404, {"error": {"message": "Unknown endpoint"}})
        self.send_json(200, {"object": "list", "data": [
            {"id": "askterm", "object": "model", "owned_by": "local"}
        ]})

    def do_POST(self):
        if not self.authorized():
            return
        if self.path != "/v1/chat/completions":
            return self.send_json(404, {"error": {"message": "Unknown endpoint"}})
        if self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers:
            return self.send_json(400, {"error": {"message": "Expected JSON with Content-Length"}})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 131072:
                return self.send_json(413, {"error": {"message": "Invalid request size"}})
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError
            body = json.loads(raw)
            if not isinstance(body, dict) or body.get("model", "askterm") != "askterm":
                raise ValueError
            messages = body["messages"]
            count = body.get("max_tokens", 128)
            stream = body.get("stream", False)
            if (not isinstance(messages, list) or not 1 <= len(messages) <= 64
                    or type(count) is not int or not 1 <= count <= 1024
                    or type(stream) is not bool or body.get("tools") or body.get("n", 1) != 1
                    or body.get("temperature", 0) != 0):
                raise ValueError
            history = []
            for item in messages:
                if not isinstance(item, dict) or not isinstance(item.get("content"), str):
                    raise ValueError
                role = item["role"]
                if not isinstance(role, str) or role not in engine.ROLES:
                    raise ValueError
                text = item["content"]
                text.encode("utf-8")
                history.append((role, text))
        except (ConnectionError, TimeoutError):
            return
        except (ValueError, KeyError, TypeError, RecursionError):
            return self.send_json(400, {"error": {"message": "Invalid chat request. Use text messages and temperature 0"}})
        meta = {"id": "chatcmpl-" + uuid.uuid4().hex, "created": int(time.time()), "model": "askterm"}
        stats = {}
        started = False
        try:
            with closing(engine.generate(history, count, stats=stats, cancelled=self.disconnected)) as pieces:
                if not stream:
                    text = "".join(pieces)
                    return self.send_json(200, {**meta, "object": "chat.completion", "choices": [{
                        "index": 0, "message": {"role": "assistant", "content": text},
                        "finish_reason": stats["finish_reason"]
                    }]})
                first = next(pieces, "")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                started = True

                def chunk(delta, reason=None):
                    payload = {**meta, "object": "chat.completion.chunk", "choices": [
                        {"index": 0, "delta": delta, "finish_reason": reason}
                    ]}
                    self.wfile.write(b"data: " + json.dumps(payload).encode() + b"\n\n")

                chunk({"role": "assistant", "content": first})
                for piece in pieces:
                    if piece:
                        chunk({"content": piece})
                chunk({}, stats["finish_reason"])
                self.wfile.write(b"data: [DONE]\n\n")
        except (ConnectionError, TimeoutError):
            return
        except (OSError, ValueError):
            if not started:
                self.send_json(422, {"error": {"message": "Check the local model and context size"}})


def serve(port):
    if not engine.model_path().is_file():
        raise ValueError("Run askterm setup before starting the server")
    token = os.environ.get("ASKTERM_API_KEY") or secrets.token_urlsafe(24)
    if not token.isascii() or not token.isprintable() or len(token) < 16:
        raise ValueError("ASKTERM_API_KEY requires at least 16 printable ASCII characters")
    with HTTPServer(("127.0.0.1", port), Handler) as server:
        server.token = token
        print(f"Serving http://127.0.0.1:{server.server_port}/v1", flush=True)
        if not os.environ.get("ASKTERM_API_KEY"):
            print(f"Session key: {token}", flush=True)
        server.serve_forever()
