"""MCP tools: one synchronous tool per workflow."""

from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools import Tool
from pydantic import BaseModel, Field, create_model

from .config import Config, WorkflowConfig
from .images import resolve_image, user_message
from .workflows import WorkflowError, run_workflow

_NOT_NULL = {"not": {"type": "null"}}


def build_input_model(workflow: WorkflowConfig) -> type[BaseModel]:
    """Create the Pydantic input model for a workflow's tool.

    ``text`` is required when the workflow takes text; ``images`` (a list of
    URLs or data URLs) is required when it takes images.
    """
    fields: dict[str, Any] = {}
    text_desc = "The text input for the workflow."
    if workflow.accepts_text:
        fields["text"] = (
            str,
            Field(
                min_length=1, description=text_desc, json_schema_extra=_NOT_NULL
            ),
        )
    else:
        fields["text"] = (
            str,
            Field(
                default="",
                description="Optional text to send along with the images.",
                json_schema_extra=_NOT_NULL,
            ),
        )
    if workflow.accepts_images:
        fields["images"] = (
            list[str],
            Field(
                min_length=1,
                description=(
                    "Images as http(s) URLs or data URLs "
                    "(data:image/jpeg;base64,...)."
                ),
                json_schema_extra=_NOT_NULL,
            ),
        )
    model_name = "".join(
        p.capitalize() for p in workflow.name.replace("-", "_").split("_")
    )
    model = create_model(f"{model_name}Input", **fields)
    model.__doc__ = f"Input for the {workflow.name} workflow."
    return model


def output_schema(workflow: WorkflowConfig) -> dict[str, Any]:
    """MCP output schemas must be objects; strings are wrapped as result."""
    if workflow.is_object:
        return workflow.output_schema
    return {
        "type": "object",
        "properties": {
            "result": {"type": "string", "description": "The workflow output."}
        },
        "required": ["result"],
    }


def _examples(config: Config, workflow: WorkflowConfig) -> list[dict[str, Any]]:
    examples = []
    for ex in workflow.examples:
        args: dict[str, Any] = {}
        if ex.text or workflow.accepts_text:
            args["text"] = ex.text
        if ex.image_path or ex.image_url:
            args["images"] = [
                resolve_image(config.base_dir, ex.image_path, ex.image_url)
            ]
        examples.append({"input": args})
    return examples


def make_tool(config: Config, workflow: WorkflowConfig) -> Tool:
    """Build the MCP tool for a workflow."""
    input_model = build_input_model(workflow)

    async def run(input) -> dict[str, Any]:
        images = getattr(input, "images", [])
        messages = [user_message(input.text, images)]
        try:
            outcome = await run_workflow(config, workflow, messages)
        except WorkflowError as e:
            raise ToolError(f"{e.kind}: {e.message}")
        if workflow.is_object:
            return outcome.result
        return {"result": outcome.result}

    run.__annotations__ = {"input": input_model, "return": dict[str, Any]}
    run.__name__ = workflow.name
    run.__doc__ = workflow.description

    tool = Tool.from_function(
        run,
        name=workflow.name,
        description=workflow.description,
        output_schema=output_schema(workflow),
    )
    examples = _examples(config, workflow)
    if examples:
        tool.parameters["examples"] = examples
    return tool


def create_mcp(config: Config) -> FastMCP:
    """Create the MCP server with one tool per workflow."""
    mcp = FastMCP("llminion")
    for wf in config.workflows:
        mcp.add_tool(make_tool(config, wf))
    return mcp
