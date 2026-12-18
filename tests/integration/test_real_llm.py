"""The one test against a real LLM: a single call through one workflow.

Everything else runs against tests/stub-llm. This checks that the provider in
tests/.env accepts llminion's request (system prompt, JSON mode) and that the
answer survives the guardrails. The server runs with LLM_MAX_RETRIES=0, so this
test makes exactly one LLM call.
"""

def test_extract_person_with_the_real_llm(api, poll_job):
    response = api.post(
        "/v1/extract-person",
        json={
            "messages": [
                {"role": "user", "content": "Alice Smith turned 31 last week."}
            ]
        },
    )
    assert response.status_code == 202, response.text

    job = poll_job(response.json()["job_id"])

    assert job["status"] == "succeeded", job
    assert job["result"] == {"name": "Alice Smith", "age": 31}
    assert job["usage"]["total_tokens"] > 0
