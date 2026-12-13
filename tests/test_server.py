"""The server serves exactly what tests/llminion.yaml configures."""

def test_health(api, workflows):
    response = api.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "workflows": len(workflows)}


def test_every_workflow_has_a_rest_endpoint(api, workflows):
    paths = api.get("/openapi.json").json()["paths"]
    for wf in workflows:
        assert wf["path"] in paths, f"{wf['path']} missing from /openapi.json"
        operation = paths[wf["path"]]["post"]
        assert "202" in operation["responses"]
        assert "callbacks" in operation


def test_every_workflow_has_an_mcp_tool(mcp_tools_list, workflows):
    tools = {t.name: t for t in mcp_tools_list}
    for wf in workflows:
        assert wf["name"] in tools, f"MCP tool {wf['name']} missing"
        tool = tools[wf["name"]]
        assert tool.description == wf["description"]
        assert tool.outputSchema["type"] == "object"


def test_mcp_input_schema_follows_content_types(mcp_tools_list, workflows):
    tools = {t.name: t for t in mcp_tools_list}
    for wf in workflows:
        content_types = wf.get("input_requirements", {}).get(
            "content_types", ["text"]
        )
        schema = tools[wf["name"]].inputSchema
        props = schema["properties"]["input"]
        if "$ref" in props:
            props = schema["$defs"][props["$ref"].rsplit("/", 1)[-1]]
        required = set(props.get("required", []))
        assert ("text" in required) == ("text" in content_types), wf["name"]
        assert ("images" in required) == ("image" in content_types), wf["name"]


def test_list_workflows(api, workflows):
    response = api.get("/private/v1/workflows")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == len(workflows)
    by_name = {w["name"]: w for w in data["workflows"]}
    for wf in workflows:
        listed = by_name[wf["name"]]
        assert listed["path"] == wf["path"]
        assert listed["has_evaluation"] == ("evaluation" in wf)
