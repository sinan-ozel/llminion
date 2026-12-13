"""Workflow evaluation endpoints.

Tests in this file run in order: one evaluation per workflow can run at a time,
so each test waits for the previous run to end.
"""

import time
from datetime import datetime

import pytest

WORKFLOW = "/v1/extract-nutrition-information"
EVAL_URL = f"/private/evaluate{WORKFLOW}"
RESULTS_URL = f"{EVAL_URL}/results"
TERMINAL = {"completed", "error", "cancelled", "idle"}


def wait_until_done(api, timeout: float = 300) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = api.get(RESULTS_URL).json()
        if data["status"] in TERMINAL:
            return data
        time.sleep(2)
    pytest.fail(f"Evaluation did not finish within {timeout}s")


def test_evaluation_runs_and_passes(api):
    response = api.post(EVAL_URL)
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["workflow_path"] == WORKFLOW
    assert "message" in data

    time.sleep(0.5)
    data = api.get(RESULTS_URL).json()
    assert data["status"] == "running"
    assert data["current_evaluation"] == WORKFLOW
    assert data["workflow_path"] == WORKFLOW
    datetime.fromisoformat(data["started_at"])

    final = wait_until_done(api)
    assert final["status"] == "completed", final
    assert final["current_evaluation"] is None

    results = final["results"]
    assert results["total_cases"] == 1
    assert len(results["cases"]) == results["total_cases"]
    assert isinstance(results["duration"], (int, float))
    assert results["failed_cases"] == 0, results
    assert results["passed_cases"] == results["total_cases"]

    for case in results["cases"]:
        assert case["passed"] is True, case
        assert case["repeat"] == 2 and case["threshold"] == 2
        assert case["pass_count"] + case["fail_count"] == case["repeat"]
        for run in case["runs"]:
            assert isinstance(run["run"], int)
            assert isinstance(run["duration"], (int, float))
            for step in run["steps"]:
                assert isinstance(step["step"], int)
                assert isinstance(step["actual"], str)
                assert isinstance(step["duration"], (int, float))
                assert step["passed"] is True
                assert all(e["passed"] for e in step["expectations"])


def test_second_evaluation_while_running_is_409(api):
    assert api.post(EVAL_URL).status_code == 201
    response = api.post(EVAL_URL)
    assert response.status_code == 409
    assert "already in progress" in response.json()["detail"].lower()
    wait_until_done(api)


def test_evaluation_can_be_cancelled(api):
    assert api.post(EVAL_URL).status_code == 201

    response = api.post(
        "/private/cancel-evaluation", json={"workflow_path": WORKFLOW}
    )
    assert response.status_code == 200, response.text
    assert response.json()["workflow_path"] == WORKFLOW

    data = wait_until_done(api, timeout=30)
    assert data["status"] == "cancelled"
    assert data["cancelled"] is True
    assert "cancelled" in data["error"].lower()


def test_cancel_when_nothing_is_running_is_404(api):
    response = api.post(
        "/private/cancel-evaluation", json={"workflow_path": WORKFLOW}
    )
    assert response.status_code == 404
    assert "no running evaluation" in response.json()["detail"].lower()


def test_unknown_workflow_is_404(api):
    response = api.post("/private/evaluate/v1/non-existent-workflow")
    assert response.status_code == 404
    assert "not found" in response.json()["detail"].lower()


def test_workflow_without_evaluation_is_422(api):
    response = api.post("/private/evaluate/v1/summarize-text")
    assert response.status_code == 422
    assert "evaluation" in response.json()["detail"].lower()


def test_results_for_never_evaluated_workflow_is_idle(api):
    data = api.get("/private/evaluate/v1/summarize-text/results").json()
    assert data["status"] == "idle"
    assert data["results"] is None
