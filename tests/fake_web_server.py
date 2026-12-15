import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class _FakeWebHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    response_delay_s = 0.0

    def do_GET(self) -> None:
        if self.response_delay_s:
            time.sleep(self.response_delay_s)
        body = json.dumps({"id": self.path.rsplit("/", 1)[-1], "call_number": "C-0001"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        # Mimics POST /{resource}/{id}/tasks -> 202 + a freshly minted task id.
        body = json.dumps({"id": str(uuid.uuid4()), "status": "queued"}).encode()
        self.send_response(202)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        pass


def set_fake_web_server_delay(delay_seconds: float) -> None:
    _FakeWebHandler.response_delay_s = delay_seconds


@pytest.fixture
def fake_web_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeWebHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        _FakeWebHandler.response_delay_s = 0.0
        server.shutdown()
        thread.join(timeout=5)
