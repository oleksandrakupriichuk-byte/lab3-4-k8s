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
