from loadgen.stepped import ConnectionPool


class FakeSession:
    def __init__(self):
        self.request_count = 0
        self.closed = False

    def close(self):
        self.closed = True


def test_connection_pool_replaces_a_session_after_100_requests():
    created: list[FakeSession] = []

    def factory():
        session = FakeSession()
        created.append(session)
        return session

    pool = ConnectionPool(num_connections=8, session_factory=factory)
    for _ in range(850):
        session = pool.acquire()
        session.request_count += 1

    assert all(s.request_count <= 100 for s in created)
    assert len(created) > 8
    assert sum(1 for s in created if not s.closed) == 8
    assert all(s.request_count == 100 for s in created if s.closed)


def test_run_phase_holds_at_most_num_connections_distinct_tcp_connections():
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from loadgen.stepped import run_phase

    seen_ports: list[int] = []
    lock = threading.Lock()

    class _CountingHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # BaseHTTPRequestHandler defaults to 1.0 (no keep-alive)

        def do_GET(self):
            time.sleep(0.02)
            with lock:
                seen_ports.append(self.client_address[1])
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _CountingHandler)
    port = server.server_address[1]
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        url_template = f"http://127.0.0.1:{port}/{{id}}"
        run_phase(url_template, ["x"], rate=50.0, duration_s=2.0, start_time=time.time() + 0.2, num_connections=4)
    finally:
        server.shutdown()
        server_thread.join()

    assert len(set(seen_ports)) <= 4
