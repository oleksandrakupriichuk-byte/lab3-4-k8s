from fake_web_server import fake_web_server  # noqa: F401

from loadgen.tasks import create_tasks


def test_create_tasks_posts_at_the_given_rate_and_returns_created_ids(fake_web_server):
    record_ids = [f"record-{i}" for i in range(10)]
    ids = create_tasks(fake_web_server, record_ids=record_ids, rate=50.0, duration_s=1.0)
    assert len(ids) == 50
    assert len(set(ids)) == 50
