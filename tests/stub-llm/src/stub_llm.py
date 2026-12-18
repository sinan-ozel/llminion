"""A stand-in for an OpenAI-compatible LLM, used by the test suite.

It answers ``POST /v1/chat/completions`` for the workflows in
tests/llminion.yaml, recognising each one by its system prompt, so the whole
suite (hand-written, pytest-mcp-tools and pytest-openapi tests) runs without a
real model, a key or a rate limit.

The answers are deliberately untidy, the way real models are: padded with
whitespace and wrapped in code fences, so llminion's guardrails are exercised
on every call. An unknown prompt gets the example JSON from the format
instructions, or "ok" for string outputs.

Requests that carry an image are answered after ``STUB_IMAGE_LATENCY`` seconds
(default 2), so evaluations stay "running" long enough for the tests that watch
and cancel them. Every other request waits ``STUB_LATENCY`` seconds (default
0.05).
"""

import json
import os
import re
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.getenv("STUB_PORT", "8080"))
LATENCY = float(os.getenv("STUB_LATENCY", "0.05"))
IMAGE_LATENCY = float(os.getenv("STUB_IMAGE_LATENCY", "2"))

CAPITALS = {
    "france": "Paris",
    "germany": "Berlin",
    "italy": "Rome",
    "japan": "Tokyo",
    "spain": "Madrid",
}
_NAME = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\b")
_AGE = re.compile(r"\b(\d{1,3})\b")
_EXAMPLE_JSON = re.compile(r"```json\s*(.*?)\s*```", re.DOTALL)


def split_messages(messages: list[dict]) -> tuple[str, str, bool]:
    """Return (system prompt, user text, whether any image was sent)."""
    system, user, has_image = [], [], False
    for message in messages:
        content = message.get("content")
        parts = content if isinstance(content, list) else [content]
        for part in parts:
            if isinstance(part, str):
                text = part
            elif isinstance(part, dict) and part.get("type") == "text":
                text = part.get("text") or ""
            elif isinstance(part, dict) and part.get("type") == "image_url":
                has_image = True
                continue
            else:
                continue
            (system if message.get("role") == "system" else user).append(text)
    return "\n".join(system), "\n".join(user), has_image


def summarize(text: str) -> str:
    words = text.replace("`", "").split()[:12]
    summary = " ".join(words) if words else "Nothing to summarize."
    return f"\n  {summary}  \n"


def extract_person(text: str) -> str:
    name = _NAME.search(text)
    age = _AGE.search(text)
    person = {
        "name": f"  {name.group(1) if name else 'Unknown Person'} ",
        "age": int(age.group(1)) if age else 0,
    }
    return f"```json\n{json.dumps(person)}\n```"


def capital_city(text: str) -> str:
    lowered = text.lower()
    capital = next(
        (city for country, city in CAPITALS.items() if country in lowered),
        "Unknown",
    )
    return f"\n```\n{capital}\n```\n"


def answer(system: str, user: str) -> str:
    """The stub's reply for one chat request."""
    prompt = system.lower()
    if "summarize" in prompt:
        return summarize(user)
    if "full name and their age" in prompt:
        return extract_person(user)
    if "capital city" in prompt:
        return capital_city(user)
    if "book cover" in prompt:
        return " The Big Stick \n"
    if "nutrition" in prompt:
        return json.dumps(
            {"calories": 180, "serving_size": 40.0, "unit": " g "}
        )
    example = _EXAMPLE_JSON.search(system)
    return example.group(1) if example else "ok"


def completion(model: str, content: str, prompt_words: int) -> dict:
    completion_tokens = max(1, len(content.split()))
    prompt_tokens = max(1, prompt_words)
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"status": "ok"})
        elif self.path.rstrip("/").endswith("/models"):
            self._send(200, {"object": "list", "data": [{"id": "stub"}]})
        else:
            self._send(404, {"error": {"message": "not found"}})

    def do_POST(self):
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._send(404, {"error": {"message": "not found"}})
            return
        length = int(self.headers.get("Content-Length", 0))
        try:
            request = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._send(400, {"error": {"message": "invalid JSON"}})
            return
        system, user, has_image = split_messages(request.get("messages", []))
        time.sleep(IMAGE_LATENCY if has_image else LATENCY)
        content = answer(system, user)
        words = len(system.split()) + len(user.split())
        self._send(
            200, completion(request.get("model", "stub"), content, words)
        )

    def log_message(self, fmt, *args):
        print(f"stub-llm: {self.command} {self.path}", flush=True)


if __name__ == "__main__":
    print(f"stub-llm listening on :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
