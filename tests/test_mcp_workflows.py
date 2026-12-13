"""Workflows called as MCP tools."""

import pytest
from conftest import image_data_url

pytestmark = pytest.mark.anyio


async def test_string_workflow_returns_result(mcp_call):
    out = await mcp_call(
        "summarize_text",
        input={"text": "The meeting moved from Monday to Wednesday at 3pm."},
    )
    assert "error" not in out, out
    assert isinstance(out["result"], str)
    assert out["result"] == out["result"].strip()
    assert "```" not in out["result"]


async def test_object_workflow_returns_structured_content(mcp_call):
    out = await mcp_call("extract_person", input={"text": "Carol Diaz is 45."})
    assert "error" not in out, out
    assert out["name"] == "Carol Diaz"
    assert out["age"] == 45


async def test_fenced_answer_is_cleaned(mcp_call):
    out = await mcp_call("capital_city_fenced", input={"text": "Italy"})
    assert "error" not in out, out
    assert "```" not in out["result"]
    assert out["result"] == out["result"].strip()
    assert "rome" in out["result"].lower()


async def test_image_workflow(mcp_call):
    out = await mcp_call(
        "book_title_extraction",
        input={"images": [image_data_url("book_cover.jpg")]},
    )
    assert "error" not in out, out
    assert "THE BIG STICK" in out["result"].upper()


async def test_image_workflow_requires_an_image(mcp_call):
    out = await mcp_call("book_title_extraction", input={"images": []})
    assert "error" in out


async def test_null_text_is_rejected(mcp_call):
    out = await mcp_call("summarize_text", input={"text": None})
    assert "error" in out
