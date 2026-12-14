"""Asynchronous workflow jobs: shared state, bounded concurrency, callbacks."""

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx

from .config import Config, WorkflowConfig
from .state import State
from .workflows import WorkflowError, run_workflow

logger = logging.getLogger(__name__)

TERMINAL = ("succeeded", "failed")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobStore:
    """Keeps jobs in the shared ``State``, runs them with bounded concurrency,
    and POSTs each finished job to its ``callback_url`` (if any).

    A job runs on the replica that accepted it, but any replica can answer
    ``GET /v1/jobs/{id}``. A job whose replica died is reported as failed.
    """

    def __init__(self, config: Config, state: State | None = None):
        self.config = config
        self.state = state or State(config.state)
        self._semaphore = asyncio.Semaphore(config.jobs.max_concurrency)
        self._tasks: set[asyncio.Task] = set()

    @staticmethod
    def _name(job_id: str) -> str:
        return f"job:{job_id}"

    def get(self, job_id: str) -> dict[str, Any] | None:
        """Return the public view of a job, or None."""
        name = self._name(job_id)
        job = self.state.get(name)
        if job and job["status"] not in TERMINAL and not self.state.held(name):
            logger.warning("Job %s was abandoned by its replica", job_id)
            job["status"] = "failed"
            job["error"] = {
                "type": "interrupted",
                "message": "The replica running this job stopped before it "
                "finished; submit it again.",
                "llm_response": None,
            }
            job["finished_at"] = _now()
            self._save(job)
        return job

    def submit(
        self,
        workflow: WorkflowConfig,
        messages: list[dict[str, Any]],
        temperature: float | None,
        max_tokens: int | None,
        callback_url: str | None,
    ) -> dict[str, Any]:
        """Queue a job and return its initial state."""
        job_id = uuid.uuid4().hex
        job = {
            "job_id": job_id,
            "workflow": workflow.name,
            "status": "queued",
            "created_at": _now(),
            "finished_at": None,
            "result": None,
            "error": None,
            "usage": None,
        }
        self.state.claim(self._name(job_id))
        self._save(job)
        self._evict()
        task = asyncio.create_task(
            self._run(
                job, workflow, messages, temperature, max_tokens, callback_url
            )
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job

    def _save(self, job: dict[str, Any]) -> None:
        name = self._name(job["job_id"])
        self.state.put(name, job)
        if job["status"] in TERMINAL:
            self.state.expire_in(name, self.config.state.job_ttl)

    def _evict(self) -> None:
        """Drop the oldest finished jobs beyond the retention limit.

        Shared state expires jobs by age instead (``state.job_ttl``).
        """
        if self.state.shared:
            return
        names = self.state.names("job:")
        excess = len(names) - self.config.jobs.retention
        if excess <= 0:
            return
        finished = [n for n in names if self.state.get(n)["status"] in TERMINAL]
        for name in finished[:excess]:
            self.state.delete(name)

    async def _run(
        self, job, workflow, messages, temperature, max_tokens, callback_url
    ):
        name = self._name(job["job_id"])
        beat = (
            asyncio.create_task(self.state.heartbeat(name))
            if self.state.shared
            else None
        )
        try:
            async with self._semaphore:
                job["status"] = "running"
                self._save(job)
                try:
                    outcome = await run_workflow(
                        self.config,
                        workflow,
                        messages,
                        temperature,
                        max_tokens,
                    )
                    job["result"] = outcome.result
                    job["usage"] = outcome.usage
                    job["status"] = "succeeded"
                except WorkflowError as e:
                    logger.warning(
                        "Job %s (%s) failed: %s",
                        job["job_id"],
                        workflow.name,
                        e,
                    )
                    job["error"] = e.to_dict()
                    job["status"] = "failed"
                except Exception as e:  # never leave a job hanging
                    logger.exception("Job %s crashed", job["job_id"])
                    job["error"] = {
                        "type": "internal_error",
                        "message": str(e),
                        "llm_response": None,
                    }
                    job["status"] = "failed"
                job["finished_at"] = _now()
                self._save(job)
        finally:
            if beat:
                beat.cancel()
            self.state.release(name)
        if callback_url:
            await self._deliver(job, callback_url)

    async def _deliver(self, job: dict[str, Any], url: str) -> None:
        """POST the finished job to the callback URL, retrying on failure."""
        cfg = self.config.jobs
        async with httpx.AsyncClient(timeout=cfg.callback_timeout) as client:
            for attempt in range(1, cfg.callback_retries + 1):
                try:
                    response = await client.post(url, json=job)
                    if response.status_code < 400:
                        return
                    logger.warning(
                        "Callback for job %s got HTTP %s (attempt %d)",
                        job["job_id"],
                        response.status_code,
                        attempt,
                    )
                except httpx.HTTPError as e:
                    logger.warning(
                        "Callback for job %s failed (attempt %d): %s",
                        job["job_id"],
                        attempt,
                        e,
                    )
                if attempt < cfg.callback_retries:
                    await asyncio.sleep(2 ** (attempt - 1))
        logger.error(
            "Giving up on callback for job %s to %s", job["job_id"], url
        )
