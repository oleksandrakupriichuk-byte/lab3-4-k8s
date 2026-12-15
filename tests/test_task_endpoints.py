import uuid

from conftest import valid_payload


def create_a_call(client) -> str:
    resp = client.post("/emergency-calls", json=valid_payload())
    assert resp.status_code == 201
    return resp.json()["id"]


def test_post_tasks_returns_202_with_task_body(client):
    call_id = create_a_call(client)
    resp = client.post(f"/emergency-calls/{call_id}/tasks")
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "queued"
    assert body["record_id"] == call_id


def test_post_tasks_accepts_an_optional_run_after(client):
    from datetime import datetime, timedelta, timezone

    call_id = create_a_call(client)
    future = (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat()
    resp = client.post(f"/emergency-calls/{call_id}/tasks", json={"run_after": future})
    assert resp.status_code == 202
    assert resp.json()["run_after"] is not None


def test_post_tasks_404_when_record_missing(client):
    resp = client.post(f"/emergency-calls/{uuid.uuid4()}/tasks")
    assert resp.status_code == 404


def test_get_task_by_id_returns_the_task(client):
    call_id = create_a_call(client)
    task_id = client.post(f"/emergency-calls/{call_id}/tasks").json()["id"]
    resp = client.get(f"/tasks/{task_id}")
    assert resp.status_code == 200
    assert resp.json()["id"] == task_id
    assert resp.json()["result"] is None


def test_get_task_404_when_missing(client):
    resp = client.get(f"/tasks/{uuid.uuid4()}")
    assert resp.status_code == 404


def test_get_tasks_filters_by_status_and_paginates(client):
    call_id = create_a_call(client)
    for _ in range(3):
        client.post(f"/emergency-calls/{call_id}/tasks")

    resp = client.get("/tasks", params={"status": "queued", "limit": 2, "offset": 0})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    assert len(body["items"]) == 2
    assert body["limit"] == 2
    assert body["offset"] == 0
