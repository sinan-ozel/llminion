"""REST API: one asynchronous POST endpoint per workflow, plus jobs, health and
the private evaluation endpoints."""

from typing import Annotated, Any, Literal, Union

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, HttpUrl

from .config import Config, WorkflowConfig
from .evaluation import Evaluator
from .images import resolve_image, user_message
from .jobs import JobStore
from .workflows import example_from_schema


def _no_null(schema: dict[str, Any]) -> None:
    """Optional field: omit to use the default, but never send null."""
    schema.pop("default", None)
    schema["not"] = {"type": "null"}


# ------------------------------------------------------------ request models


class TextPart(BaseModel):
    """A text part of a multimodal message."""

    type: Literal["text"] = Field(description="Always 'text'.")
    text: str = Field(description="The text content.")


class ImageURL(BaseModel):
    """Where to find an image."""

    url: str = Field(
        description="An http(s) URL or a data URL (data:image/jpeg;base64,...)."
    )


class ImagePart(BaseModel):
    """An image part of a multimodal message."""

    type: Literal["image_url"] = Field(description="Always 'image_url'.")
    image_url: ImageURL = Field(description="The image location.")


ContentPart = Annotated[Union[TextPart, ImagePart], Field(discriminator="type")]


class Message(BaseModel):
    """An OpenAI-style chat message."""

    role: Literal["system", "user", "assistant"] = Field(
        description="Who wrote the message."
    )
    content: str | list[ContentPart] = Field(
        description="Plain text, or a list of text and image_url parts."
    )


class WorkflowRequest(BaseModel):
    """Input for a workflow endpoint."""

    messages: list[Message] = Field(
        min_length=1,
        description=(
            "The input as OpenAI-style messages. The workflow prompt is "
            "added as the system message."
        ),
    )
    callback_url: HttpUrl = Field(
        default=None,
        description=(
            "Optional. When the job finishes, the job object (same shape as "
            "GET /v1/jobs/{job_id}) is POSTed here as JSON."
        ),
        json_schema_extra=_no_null,
    )
    temperature: float = Field(
        default=None,
        ge=0,
        le=2,
        description="Sampling temperature. Defaults to the workflow's setting.",
        json_schema_extra=_no_null,
    )
    max_tokens: int = Field(
        default=None,
        ge=1,
        description="Maximum tokens to generate. Defaults to the workflow's setting.",
        json_schema_extra=_no_null,
    )


# ----------------------------------------------------------- response models


class Usage(BaseModel):
    """Token usage reported by the LLM."""

    prompt_tokens: int = Field(description="Tokens in the prompt.")
    completion_tokens: int = Field(description="Tokens in the completion.")
    total_tokens: int = Field(description="Total tokens.")


class JobError(BaseModel):
    """Why a job failed."""

    type: str = Field(
        description=(
            "Error kind: llm_timeout, llm_error, empty_response, invalid_json, "
            "not_an_object, multiple_blocks, schema_mismatch or internal_error."
        )
    )
    message: str = Field(description="Human-readable explanation.")
    llm_response: str | None = Field(
        default=None, description="The raw LLM output, when there was one."
    )


class Job(BaseModel):
    """A workflow job and, once finished, its result."""

    job_id: str = Field(description="Job identifier.")
    workflow: str = Field(description="Name of the workflow.")
    status: Literal["queued", "running", "succeeded", "failed"] = Field(
        description="Job state."
    )
    created_at: str = Field(description="ISO 8601 time the job was accepted.")
    finished_at: str | None = Field(
        description="ISO 8601 time the job finished."
    )
    result: Any = Field(
        description=(
            "The workflow output (string or object, per the workflow's "
            "output_schema). Null until the job succeeds."
        )
    )
    error: JobError | None = Field(description="Set when status is 'failed'.")
    usage: Usage | None = Field(description="Token usage, once finished.")


class JobAccepted(BaseModel):
    """Acknowledgement that a job was queued."""

    job_id: str = Field(description="Job identifier.")
    workflow: str = Field(description="Name of the workflow.")
    status: Literal["queued"] = Field(description="Always 'queued'.")
    status_url: str = Field(description="Where to poll for the job.")


class Detail(BaseModel):
    """An error response."""

    detail: str = Field(description="Explanation of the error.")


class Health(BaseModel):
    """Server health."""

    status: Literal["ok"] = Field(description="Always 'ok' when serving.")
    workflows: int = Field(description="Number of workflows loaded.")


class WorkflowInfo(BaseModel):
    """Summary of one workflow."""

    name: str = Field(description="Workflow name (also the MCP tool name).")
    path: str = Field(description="REST endpoint path.")
    description: str = Field(description="What the workflow does.")
    provider: str | None = Field(
        description="Named provider, or null for default."
    )
    has_evaluation: bool = Field(description="Whether evaluation cases exist.")


class WorkflowList(BaseModel):
    """All workflows."""

    total: int = Field(description="Number of workflows.")
    workflows: list[WorkflowInfo] = Field(description="The workflows.")


class EvaluationStarted(BaseModel):
    """Acknowledgement that an evaluation started."""

    message: str = Field(description="Confirmation message.")
    workflow_path: str = Field(description="Path of the evaluated workflow.")
    started_at: str = Field(description="ISO 8601 start time.")


class EvaluationStatus(BaseModel):
    """Status and results of a workflow's most recent evaluation."""

    status: Literal["idle", "running", "completed", "error", "cancelled"] = (
        Field(description="Evaluation state.")
    )
    workflow_path: str = Field(description="Path of the workflow.")
    current_evaluation: str | None = Field(
        description="Path being evaluated right now, or null."
    )
    started_at: str | None = Field(
        default=None, description="ISO 8601 start time."
    )
    cancelled: bool | None = Field(
        default=None, description="Whether it was cancelled."
    )
    results: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Results once completed: total_cases, passed_cases, failed_cases, "
            "duration, cases (and errors when any case failed)."
        ),
    )
    error: str | None = Field(
        default=None, description="Error message, if any."
    )


class CancelRequest(BaseModel):
    """Which evaluation to cancel."""

    workflow_path: str = Field(
        description="Path of the workflow, e.g. /v1/extract-nutrition-information."
    )


class CancelResponse(BaseModel):
    """Acknowledgement of a cancellation."""

    message: str = Field(description="Confirmation message.")
    workflow_path: str = Field(description="Path of the workflow.")


# ----------------------------------------------------------------- examples


def _request_example(
    config: Config, workflow: WorkflowConfig
) -> dict[str, Any]:
    if workflow.examples:
        ex = workflow.examples[0]
        images = []
        if ex.image_path or ex.image_url:
            images.append(
                resolve_image(config.base_dir, ex.image_path, ex.image_url)
            )
        message = user_message(ex.text, images)
    else:
        message = {"role": "user", "content": "Your message here"}
    return {"messages": [message]}


def _result_example(workflow: WorkflowConfig) -> Any:
    return example_from_schema(workflow.output_schema)


def _job_example(workflow: WorkflowConfig) -> dict[str, Any]:
    return {
        "job_id": "3f2b9c1e8d7a4b6c9e0f1a2b3c4d5e6f",
        "workflow": workflow.name,
        "status": "succeeded",
        "created_at": "2026-01-01T12:00:00+00:00",
        "finished_at": "2026-01-01T12:00:02+00:00",
        "result": _result_example(workflow),
        "error": None,
        "usage": {
            "prompt_tokens": 56,
            "completion_tokens": 31,
            "total_tokens": 87,
        },
    }


def _job_schema(workflow: WorkflowConfig) -> dict[str, Any]:
    """The callback payload schema, with this workflow's result type."""
    schema = Job.model_json_schema(ref_template="#/components/schemas/{model}")
    schema.pop("$defs", None)
    result_schema = dict(workflow.output_schema)
    result_schema.setdefault("description", "The workflow output.")
    schema["properties"]["result"] = {
        "anyOf": [result_schema, {"type": "null"}],
        "description": "The workflow output; null unless status is 'succeeded'.",
    }
    return schema


# ------------------------------------------------------------------ routing


def build_router(
    config: Config, jobs: JobStore, evaluator: Evaluator
) -> APIRouter:
    """Create all REST routes for the given configuration."""
    router = APIRouter()
    by_path = {wf.path: wf for wf in config.workflows}

    @router.get(
        "/health",
        response_model=Health,
        tags=["system"],
        summary="Health check",
        description="Returns ok when the server is up.",
        responses={
            200: {
                "content": {
                    "application/json": {
                        "example": {
                            "status": "ok",
                            "workflows": len(config.workflows),
                        }
                    }
                }
            }
        },
    )
    async def health() -> Health:
        return Health(status="ok", workflows=len(config.workflows))

    for wf in config.workflows:
        _add_workflow_route(router, config, jobs, wf)

    example_job = _job_example(config.workflows[0])

    @router.get(
        "/v1/jobs/{job_id}",
        response_model=Job,
        tags=["jobs"],
        summary="Get a job",
        description=(
            "Returns the job's state and, once finished, its result or error. "
            "Jobs are kept in memory and are lost on restart."
        ),
        responses={
            200: {"content": {"application/json": {"example": example_job}}},
            404: {
                "model": Detail,
                "description": "Unknown job id",
                "content": {
                    "application/json": {"example": {"detail": "Job not found"}}
                },
            },
        },
    )
    async def get_job(job_id: str) -> dict[str, Any]:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(
                status_code=404, detail=f"Job not found: {job_id}"
            )
        return job

    @router.get(
        "/private/v1/workflows",
        response_model=WorkflowList,
        tags=["private"],
        summary="List workflows",
        description="All configured workflows with their metadata.",
    )
    async def list_workflows() -> WorkflowList:
        return WorkflowList(
            total=len(config.workflows),
            workflows=[
                WorkflowInfo(
                    name=w.name,
                    path=w.path,
                    description=w.description,
                    provider=w.provider,
                    has_evaluation=w.evaluation is not None,
                )
                for w in config.workflows
            ],
        )

    @router.get(
        "/private/evaluate/{workflow_path:path}/results",
        response_model=EvaluationStatus,
        response_model_exclude_none=False,
        tags=["private"],
        summary="Get evaluation results",
        description="Status of the running evaluation, or results of the last one.",
    )
    async def evaluation_results(workflow_path: str) -> dict[str, Any]:
        return evaluator.status("/" + workflow_path)

    @router.post(
        "/private/evaluate/{workflow_path:path}",
        status_code=201,
        response_model=EvaluationStarted,
        tags=["private"],
        summary="Start an evaluation",
        description=(
            "Runs the workflow's evaluation cases in the background. Poll "
            "/private/evaluate{path}/results for progress."
        ),
        responses={
            404: {"model": Detail, "description": "Unknown workflow"},
            409: {"model": Detail, "description": "Already running"},
            422: {"model": Detail, "description": "Workflow has no evaluation"},
        },
    )
    async def start_evaluation(workflow_path: str) -> EvaluationStarted:
        path = "/" + workflow_path
        wf = by_path.get(path)
        if wf is None:
            raise HTTPException(404, f"Workflow not found for path: {path}")
        if evaluator.is_running(path):
            raise HTTPException(
                409, f"Evaluation already in progress for: {path}"
            )
        if path not in evaluator.cases:
            raise HTTPException(
                422, f"Workflow does not have an evaluation section: {path}"
            )
        started_at = evaluator.start(wf)
        if started_at is None:  # another request or replica won the race
            raise HTTPException(
                409, f"Evaluation already in progress for: {path}"
            )
        return EvaluationStarted(
            message=f"Evaluation started for workflow: {path}",
            workflow_path=path,
            started_at=started_at,
        )

    @router.post(
        "/private/cancel-evaluation",
        response_model=CancelResponse,
        tags=["private"],
        summary="Cancel an evaluation",
        description="Cancels a running evaluation; its status becomes 'cancelled'.",
        responses={404: {"model": Detail, "description": "Nothing running"}},
    )
    async def cancel_evaluation(body: CancelRequest) -> CancelResponse:
        if not evaluator.cancel(body.workflow_path):
            raise HTTPException(
                404, f"No running evaluation found for: {body.workflow_path}"
            )
        return CancelResponse(
            message=f"Evaluation cancelled for workflow: {body.workflow_path}",
            workflow_path=body.workflow_path,
        )

    return router


def _add_workflow_route(
    router: APIRouter, config: Config, jobs: JobStore, wf: WorkflowConfig
) -> None:
    description = wf.description
    if wf.input_requirements.description:
        description += f"\n\n**Input:** {wf.input_requirements.description}"
    description += (
        "\n\nAsynchronous: returns 202 with a job id. The result is POSTed to "
        "`callback_url` when given, and can always be polled at "
        "`GET /v1/jobs/{job_id}`."
    )
    job_schema = _job_schema(wf)

    allowed_hosts = set(config.jobs.callback_allowed_hosts)

    async def submit(body: WorkflowRequest) -> JSONResponse:
        if (
            body.callback_url
            and allowed_hosts
            and body.callback_url.host not in allowed_hosts
        ):
            raise RequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ["body", "callback_url"],
                        "msg": (
                            f"callback_url host '{body.callback_url.host}' is "
                            "not allowed; allowed hosts: "
                            + ", ".join(sorted(allowed_hosts))
                        ),
                        "input": str(body.callback_url),
                    }
                ]
            )
        messages = [m.model_dump(mode="json") for m in body.messages]
        job = jobs.submit(
            wf,
            messages,
            body.temperature,
            body.max_tokens,
            str(body.callback_url) if body.callback_url else None,
        )
        return JSONResponse(
            status_code=202,
            content={
                "job_id": job["job_id"],
                "workflow": wf.name,
                "status": "queued",
                "status_url": f"/v1/jobs/{job['job_id']}",
            },
        )

    submit.__name__ = f"submit_{wf.name}"
    router.add_api_route(
        wf.path,
        submit,
        methods=["POST"],
        status_code=202,
        response_model=JobAccepted,
        tags=["workflows"],
        summary=wf.name,
        description=description,
        responses={
            202: {
                "description": "Job accepted",
                "content": {
                    "application/json": {
                        "example": {
                            "job_id": "3f2b9c1e8d7a4b6c9e0f1a2b3c4d5e6f",
                            "workflow": wf.name,
                            "status": "queued",
                            "status_url": "/v1/jobs/3f2b9c1e8d7a4b6c9e0f1a2b3c4d5e6f",
                        }
                    }
                },
            }
        },
        openapi_extra={
            "requestBody": {
                "content": {
                    "application/json": {
                        "example": _request_example(config, wf)
                    }
                }
            },
            "callbacks": {
                "result": {
                    "{$request.body#/callback_url}": {
                        "post": {
                            "summary": f"{wf.name} result",
                            "description": "The finished job.",
                            "requestBody": {
                                "required": True,
                                "content": {
                                    "application/json": {
                                        "schema": job_schema,
                                        "example": _job_example(wf),
                                    }
                                },
                            },
                            "responses": {
                                "200": {"description": "Callback received."}
                            },
                        }
                    }
                }
            },
        },
    )


def create_api(
    config: Config, jobs: JobStore, evaluator: Evaluator, **kwargs
) -> FastAPI:
    """Create the FastAPI application."""
    app = FastAPI(
        title="llminion",
        description=(
            "Prompt workflows defined in YAML, served as asynchronous REST "
            "endpoints and as MCP tools at /mcp."
        ),
        **kwargs,
    )
    app.include_router(build_router(config, jobs, evaluator))
    return app
