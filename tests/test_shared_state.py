"""Two replicas, one state: whatever one replica accepts, the other can report.

``api`` talks to the first replica and ``peer`` to the second; both are the
same server with the same configuration and share jobs and evaluations through
Redis.
"""

import os
import time

import httpx
import pytest

PEER_URL = os.getenv("LLMINION_PEER_URL", "http://llminion-2:8000").rstrip("/")
WORKFLOW = "/v1/extract-nutrition-information"
EVAL_URL = f"/private/evaluate{WORKFLOW}"
RESULTS_URL = f"{EVAL_URL}/results"
TERMINAL = {"completed", "error", "cancelled", "idle"}


@pytest.fixture(scope="module")
def peer():
    """HTTP client for the second replica."""
    with httpx.Client(base_url=PEER_URL, timeout=30) as client:
        yield client


def wait_for_status(client, accepted: set[str], timeout: float = 60) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get(RESULTS_URL).json()
        if data["status"] in accepted:
            return data
        time.sleep(1)
    pytest.fail(f"Evaluation status never became one of {accepted}")


def test_job_submitted_on_one_replica_is_visible_on_the_other(api, peer):
    response = api.post(
        "/v1/summarize-text",
        json={"messages": [{"role": "user", "content": "Cats sleep a lot."}]},
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]

    seen = peer.get(f"/v1/jobs/{job_id}")
    assert seen.status_code == 200, seen.text
    assert seen.json()["job_id"] == job_id

    deadline = time.monotonic() + 300
    job = seen.json()
    while job["status"] not in ("succeeded", "failed"):
        assert time.monotonic() < deadline, "job did not finish"
        time.sleep(1)
        job = peer.get(f"/v1/jobs/{job_id}").json()
    assert job["status"] == "succeeded", job
    assert api.get(f"/v1/jobs/{job_id}").json() == job


def test_unknown_job_is_404_on_the_other_replica(peer):
    assert peer.get("/v1/jobs/does-not-exist").status_code == 404


def test_evaluation_started_on_one_replica_blocks_the_other(api, peer):
    assert api.post(EVAL_URL).status_code == 201
    try:
        assert wait_for_status(peer, {"running"})["status"] == "running"
        response = peer.post(EVAL_URL)
        assert response.status_code == 409, response.text
    finally:
        api.post("/private/cancel-evaluation", json={"workflow_path": WORKFLOW})
        wait_for_status(api, TERMINAL)


def test_evaluation_can_be_cancelled_from_the_other_replica(api, peer):
    assert api.post(EVAL_URL).status_code == 201

    response = peer.post(
        "/private/cancel-evaluation", json={"workflow_path": WORKFLOW}
    )
    assert response.status_code == 200, response.text

    for client in (api, peer):
        data = wait_for_status(client, TERMINAL)
        assert data["status"] == "cancelled"
        assert data["cancelled"] is True

    # The lease is released once the running replica notices, and the
    # evaluation can be started again on either replica.
    deadline = time.monotonic() + 30
    while True:
        response = peer.post(EVAL_URL)
        if response.status_code == 201:
            break
        assert response.status_code == 409, response.text
        assert time.monotonic() < deadline, "lease was never released"
        time.sleep(1)
    peer.post("/private/cancel-evaluation", json={"workflow_path": WORKFLOW})
    wait_for_status(api, TERMINAL)
