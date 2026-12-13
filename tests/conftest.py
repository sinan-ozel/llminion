"""Black-box test fixtures.

Everything here talks to the server over HTTP only:

* ``api``       — an httpx client for the REST API.
* ``callbacks`` — a small HTTP server inside the test container that receives
                  job callbacks, so tests can submit a job with a
                  ``callback_url`` and wait for the POST.
* ``mcp_call``  — calls an MCP tool via the streamable-HTTP transport.
* ``workflows`` — the workflow definitions from tests/llminion.yaml, so tests
                  can check that every configured workflow is served.
"""

import base64
import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
import yaml
from fastmcp import Client
from fastmcp.exceptions import ToolError

BASE_URL = os.getenv("LLMINION_URL", "http://llminion:8000").rstrip("/")
CALLBACK_BASE_URL = os.getenv("CALLBACK_BASE_URL", "http://test:9000").rstrip(
    "/"
)
CALLBACK_PORT = int(os.getenv("CALLBACK_PORT", "9000"))
TESTS_DIR = Path(__file__).parent
IMAGES_DIR = TESTS_DIR / "images"
JOB_TIMEOUT = 300


@pytest.fixture
def anyio_backend():
    """Run async tests on asyncio only."""
    return "asyncio"


@pytest.fixture(scope="session")
def workflows() -> list[dict]:
    """The workflows defined in the server's YAML configuration."""
    config = yaml.safe_load((TESTS_DIR / "llminion.yaml").read_text())
    return config["workflows"]


@pytest.fixture(scope="session")
def api():
    """HTTP client for the REST API."""
    with httpx.Client(base_url=BASE_URL, timeout=30) as client:
        yield client


def image_data_url(name: str) -> str:
    """Read a test image and return it as a data URL."""
    data = (IMAGES_DIR / name).read_bytes()
    mime = "image/png" if name.lower().endswith(".png") else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def image_message(name: str) -> dict:
    """An OpenAI-style user message carrying one test image."""
    return {
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": image_data_url(name)}}
        ],
    }


class CallbackReceiver:
    """Collects POSTed callbacks keyed by URL path."""

    def __init__(self):
        self.received: dict[str, list[dict]] = {}
        self._cond = threading.Condition()

    def new_url(self) -> tuple[str, str]:
        """Return (key, url) for a fresh callback endpoint."""
        key = uuid.uuid4().hex
        return key, f"{CALLBACK_BASE_URL}/callbacks/{key}"

    def record(self, key: str, payload: dict) -> None:
        with self._cond:
            self.received.setdefault(key, []).append(payload)
            self._cond.notify_all()

    def wait(self, key: str, timeout: float = JOB_TIMEOUT) -> dict:
        """Block until a callback for ``key`` arrives and return its body."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while key not in self.received:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        f"No callback for {key} within {timeout}s"
                    )
                self._cond.wait(remaining)
            return self.received[key][0]


@pytest.fixture(scope="session")
def callbacks():
    """Run the callback receiver for the whole session."""
    receiver = CallbackReceiver()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length) or b"{}")
            receiver.record(self.path.rsplit("/", 1)[-1], body)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("0.0.0.0", CALLBACK_PORT), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield receiver
    server.shutdown()


@pytest.fixture(scope="session")
def poll_job(api):
    """Poll GET /v1/jobs/{id} until the job finishes."""

    def _poll(job_id: str, timeout: float = JOB_TIMEOUT) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            response = api.get(f"/v1/jobs/{job_id}")
            assert response.status_code == 200, response.text
            job = response.json()
            if job["status"] in ("succeeded", "failed"):
                return job
            time.sleep(1)
        raise TimeoutError(f"Job {job_id} did not finish within {timeout}s")

    return _poll


@pytest.fixture(scope="session")
def mcp_call():
    """Call an MCP tool; returns structured content, or {'error': ...}."""
    url = f"{BASE_URL}/mcp"

    async def call(tool_name: str, **arguments) -> dict:
        try:
            async with Client(url, timeout=JOB_TIMEOUT) as client:
                result = await client.call_tool(tool_name, arguments)
        except ToolError as e:
            return {"error": str(e)}
        if result.structured_content is not None:
            return result.structured_content
        for item in result.content:
            if hasattr(item, "text"):
                try:
                    return json.loads(item.text)
                except json.JSONDecodeError:
                    return {"text": item.text}
        return {}

    return call


@pytest.fixture(scope="session")
def mcp_tools_list():
    """List the MCP tools the server exposes."""
    import anyio

    async def _list():
        async with Client(f"{BASE_URL}/mcp") as client:
            return await client.list_tools()

    return anyio.run(_list)
