"""Model servers on loopback. The AI tests script what they answer."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time

from letters import Application

AI = ("ai", "service")
SITE = (*AI, "routes", "policy", "router", "http", "middleware", "query", "web", "html", "json", "component", "view")
KEY = "loopback-key-5521"


class Said:
    """One question as the server got it."""

    def __init__(self, path, headers, body):
        self.path, self.headers, self.body = path, headers, body


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *_):
        pass

    def do_POST(self):
        server = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        server.asked.append(Said(self.path, self.headers, body))
        answer = server.answers.pop(0) if server.answers else status(500, "nothing left")
        try:
            answer(self)
        except (BrokenPipeError, ConnectionResetError):
            server.dropped.append(self.path)
        self.close_connection = True

    def head(self, code, headers=()):
        self.send_response(code)
        for name, value in dict({"Connection": "close", "request-id": "req_1", **dict(headers)}).items():
            self.send_header(name, value)
        self.end_headers()

    def send(self, data):
        self.wfile.write(data)
        self.wfile.flush()


@contextmanager
def model():
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.daemon_threads = True
        server.asked, server.answers, server.dropped = [], [], []
        server.origin = f"http://127.0.0.1:{server.server_port}"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield server
        finally:
            server.shutdown()


def status(code, message="", kind="", headers=(), details=None):
    """A refusal of the whole question."""
    def answer(handler):
        handler.head(code, {"Content-Type": "application/json", **dict(headers)})
        error = {"type": kind, "message": message, **({"details": details} if details else {})}
        handler.send(json.dumps({"type": "error", "error": error}).encode())
    return answer


def events(*all, wait=0, cut=False):
    """A stream of Claude. With `cut` the connection ends before the last event."""
    def answer(handler):
        handler.head(200, {"Content-Type": "text/event-stream"})
        handler.send(event({"type": "message_start", "message": {"model": "test-model", "usage": {"input_tokens": 3, "output_tokens": 1}}}))
        pause(handler, wait)
        for one in all[:-1] if cut else all:
            handler.send(event(one))
    return answer


def pause(handler, seconds):
    """Slow, with a sign of life in between as the real one gives."""
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        time.sleep(0.2)
        handler.send(event({"type": "ping"}))


def event(data):
    return f"event: {data['type']}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()


def ended(stop="end_turn", details=None):
    return [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_details": details}, "usage": {"output_tokens": 7}},
            {"type": "message_stop"}]


def block(index, start, *deltas):
    return [{"type": "content_block_start", "index": index, "content_block": start},
            *({"type": "content_block_delta", "index": index, "delta": delta} for delta in deltas),
            {"type": "content_block_stop", "index": index}]


def text(words, stop="end_turn", piece=20000, **options):
    pieces = [words[at:at + piece] for at in range(0, len(words), piece)]
    deltas = [{"type": "text_delta", "text": part} for part in pieces]
    return events(*block(0, {"type": "text", "text": ""}, *deltas), *ended(stop), **options)


def chat(*pieces, stop="stop"):
    """A stream of chat completions."""
    def answer(handler):
        handler.head(200, {"Content-Type": "text/event-stream"})
        for number, piece in enumerate(pieces):
            last = number == len(pieces) - 1
            handler.send(b"data: " + json.dumps({"model": "test-chat", "choices": [{"index": 0, "delta": piece, "finish_reason": stop if last else None}]}).encode() + b"\n\n")
        handler.send(b'data: {"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 5}}\n\ndata: [DONE]\n\n')
    return answer


def lines(*messages, stop="stop"):
    """A stream of Ollama."""
    def answer(handler):
        handler.head(200, {"Content-Type": "application/x-ndjson"})
        for number, message in enumerate(messages):
            last = {"done": True, "done_reason": stop, "prompt_eval_count": 4, "eval_count": 5} if number == len(messages) - 1 else {"done": False}
            handler.send(json.dumps({"model": "test-local", "message": {"role": "assistant", **message}, **last}).encode() + b"\n")
    return answer


def application(cli, provider, root, libraries=AI):
    app = Application(cli, provider, root, libraries)
    app.secrets.append(KEY)
    return app


def claude(server, **more):
    return {"ai": {"default": "main", "models": {"main": {"adapter": "claude", "origin": server.origin, "key": KEY, "model": "test-model", **more}}}}
