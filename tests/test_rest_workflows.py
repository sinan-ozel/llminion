"""Asynchronous REST workflows: submit, then receive the result by callback or
by polling."""

import pytest
from conftest import image_message

TEXT = (
    "The city council met on Tuesday to discuss the new bike lanes. After two "
    "hours of debate, members voted 7 to 2 to fund a pilot program on Main "
    "Street, starting next spring."
)


def submit(api, path: str, body: dict) -> dict:
    response = api.post(path, json=body)
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert accepted["status"] == "queued"
    assert accepted["status_url"] == f"/v1/jobs/{accepted['job_id']}"
    return accepted


def assert_clean_string(value):
    assert isinstance(value, str)
    assert value, "empty result"
    assert value == value.strip(), f"not trimmed: {value!r}"
    assert "```" not in value, f"fences not removed: {value!r}"


def test_text_workflow_delivers_result_to_callback(api, callbacks):
    key, url = callbacks.new_url()
    accepted = submit(
        api,
        "/v1/summarize-text",
        {"messages": [{"role": "user", "content": TEXT}], "callback_url": url},
    )

    job = callbacks.wait(key)

    assert job["job_id"] == accepted["job_id"]
    assert job["workflow"] == "summarize_text"
    assert job["status"] == "succeeded", job
    assert_clean_string(job["result"])
    assert len(job["result"].split()) <= 45
    assert job["error"] is None
    assert job["usage"]["total_tokens"] > 0


def test_polling_returns_the_same_job(api, callbacks, poll_job):
    key, url = callbacks.new_url()
    accepted = submit(
        api,
        "/v1/extract-person",
        {
            "messages": [
                {"role": "user", "content": "Bob Jones is 52 years old."}
            ],
            "callback_url": url,
        },
    )
    polled = poll_job(accepted["job_id"])
    called_back = callbacks.wait(key)
    assert polled == called_back


def test_object_workflow_returns_validated_json(api, poll_job):
    accepted = submit(
        api,
        "/v1/extract-person",
        {
            "messages": [
                {"role": "user", "content": "Alice Smith turned 31 last week."}
            ]
        },
    )
    job = poll_job(accepted["job_id"])
    assert job["status"] == "succeeded", job
    result = job["result"]
    assert isinstance(result, dict)
    assert result["name"] == "Alice Smith"
    assert result["age"] == 31


def test_fenced_string_answer_is_unwrapped_and_trimmed(api, callbacks):
    key, url = callbacks.new_url()
    submit(
        api,
        "/v1/capital-city",
        {
            "messages": [{"role": "user", "content": "Japan"}],
            "callback_url": url,
        },
    )
    job = callbacks.wait(key)
    assert job["status"] == "succeeded", job
    assert_clean_string(job["result"])
    assert "tokyo" in job["result"].lower()


def test_book_title_from_image(api, callbacks):
    key, url = callbacks.new_url()
    submit(
        api,
        "/v1/extract-book-title",
        {
            "messages": [image_message("book_cover.jpg")],
            "temperature": 0.0,
            "max_tokens": 2048,
            "callback_url": url,
        },
    )
    job = callbacks.wait(key)
    assert job["status"] == "succeeded", job
    assert_clean_string(job["result"])
    assert "THE BIG STICK" in job["result"].upper()


def test_nutrition_information_from_image(api, callbacks):
    key, url = callbacks.new_url()
    submit(
        api,
        "/v1/extract-nutrition-information",
        {
            "messages": [image_message("nutrition_label.jpeg")],
            "temperature": 0.0,
            "max_tokens": 2048,
            "callback_url": url,
        },
    )
    job = callbacks.wait(key)
    assert job["status"] == "succeeded", job
    result = job["result"]
    assert isinstance(result["calories"], int)
    assert isinstance(result["serving_size"], (int, float))
    assert isinstance(result["unit"], str)
    assert result["calories"] == 180


def test_unknown_job_is_404(api):
    response = api.get("/v1/jobs/does-not-exist")
    assert response.status_code == 404
    assert "not found" in response.json()["detail"].lower()


@pytest.mark.parametrize(
    "body",
    [
        {"messages": []},
        {"messages": None},
        {},
        {"messages": [{"role": "robot", "content": "hi"}]},
        {"messages": [{"role": "user", "content": "hi"}], "callback_url": None},
        {
            "messages": [{"role": "user", "content": "hi"}],
            "callback_url": "not-a-url",
        },
        {
            "messages": [{"role": "user", "content": "hi"}],
            "callback_url": "https://example.com/hook",
        },
        {"messages": [{"role": "user", "content": "hi"}], "temperature": 5},
        {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 0},
    ],
    ids=[
        "empty-messages",
        "null-messages",
        "missing-messages",
        "bad-role",
        "null-callback",
        "bad-callback",
        "callback-host-not-allowed",
        "temperature-too-high",
        "zero-max-tokens",
    ],
)
def test_invalid_requests_are_rejected(api, body):
    response = api.post("/v1/summarize-text", json=body)
    assert response.status_code == 422, response.text
    assert response.json()["detail"]
