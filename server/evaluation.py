"""Workflow evaluation: run the ``evaluation`` cases declared in a workflow.

Each case has steps; each step sends an input through the real workflow (same
prompt, same guardrails) and checks the result against expectations. A case
runs ``repeat`` times and passes when at least ``threshold`` runs pass. State
lives in memory, one entry per workflow path.
"""

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Config, WorkflowConfig
from .images import resolve_image
from .state import State
from .workflows import WorkflowError, run_workflow

logger = logging.getLogger(__name__)

EXPECTATION_TYPES = {
    "contains": "contains",
    "equals": "equals",
    "oneOf": "oneOf",
    "regex": "regex",
    "regexp": "regex",
    "regular_expression": "regex",
    "match": "regex",
    "in_range": "in_range",
    "range": "in_range",
    "within_range": "in_range",
    "approx_pct": "approx_pct",
    "approximate_percentage": "approx_pct",
    "percent_error": "approx_pct",
    "within_percentage": "approx_pct",
}


class EvaluationCancelled(Exception):
    """Raised inside the runner when the user cancels an evaluation."""


# ------------------------------------------------------------------ parsing


def parse_evaluation(evaluation: dict[str, Any], base_dir: Path) -> list[dict]:
    """Parse and validate a workflow's ``evaluation`` section.

    Image paths and prompt paths resolve relative to ``base_dir`` (the
    directory of the config file).
    """
    if not evaluation:
        raise ValueError("Empty evaluation configuration")
    top_prompt = evaluation.get("prompt")
    top_prompt_path = evaluation.get("prompt_path")
    if top_prompt and top_prompt_path:
        raise ValueError("Cannot have both 'prompt' and 'prompt_path'.")
    top_repeat = evaluation.get("repeat", 1)
    top_threshold = evaluation.get("threshold")

    cases = []
    for case in evaluation.get("cases", []):
        case_id = case.get("id")
        if not case_id:
            raise ValueError("Every evaluation case must have an 'id'.")
        steps = case.get("steps", [])
        if not steps:
            raise ValueError(
                f"Case '{case_id}' must contain at least one step."
            )
        repeat = int(case.get("repeat", top_repeat))
        threshold = int(case.get("threshold", top_threshold or repeat))

        parsed_steps = []
        for idx, step in enumerate(steps):
            inp = step.get("input", {}) or {}
            prompt = inp.get("prompt") or top_prompt
            prompt_path = inp.get("prompt_path") or top_prompt_path
            image_path = inp.get("image_path")
            image_url = inp.get("image_url")
            if not (prompt or prompt_path or image_path or image_url):
                raise ValueError(
                    f"Case '{case_id}', step {idx}: need text or image."
                )
            if prompt_path and not prompt_path.endswith(".md"):
                raise ValueError(
                    f"Case '{case_id}', step {idx}: prompt_path must point "
                    "to a .md file."
                )

            content: list[dict[str, Any]] = []
            if prompt:
                content.append({"type": "text", "text": prompt})
            if prompt_path:
                prompt_file = base_dir / prompt_path
                if not prompt_file.exists():
                    raise FileNotFoundError(
                        f"Prompt file not found: {prompt_path}"
                    )
                content.append(
                    {"type": "text", "text": prompt_file.read_text()}
                )
            if image_path or image_url:
                url = resolve_image(base_dir, image_path or "", image_url or "")
                content.append({"type": "image_url", "image_url": {"url": url}})

            expectations = step.get("expectations", []) or []
            for exp in expectations:
                if exp.get("type") not in EXPECTATION_TYPES:
                    raise ValueError(
                        f"Case '{case_id}', step {idx}: unknown expectation "
                        f"type '{exp.get('type')}'"
                    )
            parsed_steps.append(
                {
                    "content": content,
                    "max_tokens": (
                        int(inp["max_tokens"])
                        if inp.get("max_tokens")
                        else None
                    ),
                    "expectations": expectations,
                }
            )
        cases.append(
            {
                "id": case_id,
                "repeat": repeat,
                "threshold": threshold,
                "steps": parsed_steps,
            }
        )
    if not cases:
        raise ValueError("Evaluation must contain at least one case.")
    return cases


# ------------------------------------------------------------- expectations


def expect_equality(actual: Any, expected: Any) -> None:
    """Raise AssertionError unless ``actual`` equals ``expected``.

    For dicts, keys whose expected value is ``None`` are not checked, but
    ``actual`` must not contain keys that ``expected`` lacks.
    """
    if isinstance(expected, dict) and isinstance(actual, str):
        match = re.search(r"```(?:json)?\s*\n(.*?)\n```", actual, re.DOTALL)
        if match:
            try:
                actual = json.loads(match.group(1))
            except json.JSONDecodeError:
                pass
    if isinstance(actual, str) and isinstance(expected, str):
        actual = actual.rstrip()

    if isinstance(expected, dict) and isinstance(actual, dict):
        extra = set(actual) - set(expected)
        if extra:
            raise AssertionError(
                f"equality failed: actual has extra keys {extra}"
            )
        for key, value in expected.items():
            if value is None:
                continue
            if key not in actual:
                raise AssertionError(
                    f"equality failed for key '{key}': key missing in actual"
                )
            if actual[key] != value:
                raise AssertionError(
                    f"equality failed for key '{key}': "
                    f"output='{actual[key]}', expected='{value}'"
                )
    elif actual != expected:
        raise AssertionError(
            f"equality failed: output='{actual}', expected='{expected}'"
        )


def validate_expectation(
    parsed: Any, text: str, expectation: dict[str, Any]
) -> dict[str, Any]:
    """Check one expectation.

    ``contains``/``regex`` look at the text form; the others look at the parsed
    result.
    """
    kind = EXPECTATION_TYPES.get(expectation.get("type", ""))
    try:
        if kind == "contains":
            if str(expectation["value"]) not in text:
                return {
                    "passed": False,
                    "error": f"Response does not contain '{expectation['value']}'",
                }
        elif kind == "equals":
            expect_equality(parsed, expectation["value"])
        elif kind == "oneOf":
            values = expectation.get("values")
            if not isinstance(values, list):
                return {
                    "passed": False,
                    "error": "oneOf requires a list of 'values'",
                }
            errors = []
            for value in values:
                try:
                    expect_equality(parsed, value)
                    break
                except AssertionError as e:
                    errors.append(str(e))
            else:
                return {
                    "passed": False,
                    "error": (
                        f"Response '{parsed}' does not match any of {values}. "
                        f"Errors: {errors}"
                    ),
                }
        elif kind == "regex":
            if not re.search(expectation["value"], text):
                return {
                    "passed": False,
                    "error": (
                        f"Response '{text}' does not match regex "
                        f"'{expectation['value']}'"
                    ),
                }
        elif kind == "in_range":
            v, lo, hi = (
                float(parsed),
                float(expectation["min"]),
                float(expectation["max"]),
            )
            if not lo <= v <= hi:
                raise AssertionError(
                    f"in_range failed: output={v}, expected between {lo} and {hi}"
                )
        elif kind == "approx_pct":
            value = float(expectation["value"])
            tol = float(expectation["tolerance_pct"])
            v = float(parsed)
            lower, upper = value * (1 - tol / 100), value * (1 + tol / 100)
            if not lower <= v <= upper:
                raise AssertionError(
                    f"approx_pct failed: output={v}, expected≈{value} "
                    f"±{tol}%, range=({lower}, {upper})"
                )
        else:
            return {
                "passed": False,
                "error": f"Unknown expectation type: {expectation.get('type')}",
            }
        return {"passed": True}
    except AssertionError as e:
        return {"passed": False, "error": str(e)}
    except Exception as e:
        return {"passed": False, "error": f"Unexpected error: {e}"}


# ------------------------------------------------------------------ running


class Evaluator:
    """Runs evaluations in the background and tracks their state.

    An evaluation runs on the replica that started it. Its status is a record
    in the shared ``State``, so any replica can report it or cancel it
    (cancelling sets a flag that the running replica checks between steps).
    """

    def __init__(self, config: Config, state: State | None = None):
        self.config = config
        self.store = state or State(config.state)
        self.cases: dict[str, list[dict]] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        for wf in config.workflows:
            if wf.evaluation:
                try:
                    self.cases[wf.path] = parse_evaluation(
                        wf.evaluation, config.base_dir
                    )
                except (ValueError, FileNotFoundError) as e:
                    raise ValueError(f"Workflow '{wf.name}' evaluation: {e}")

    @staticmethod
    def _name(path: str) -> str:
        """Name of the status record and of the lease for a workflow path."""
        return f"eval:{path}"

    @staticmethod
    def _cancel_name(path: str) -> str:
        return f"eval-cancel:{path}"

    def _update(self, path: str, **changes: Any) -> None:
        record = self.store.get(self._name(path)) or {}
        record.update(changes)
        self.store.put(self._name(path), record)

    def status(self, path: str) -> dict[str, Any]:
        """Return the evaluation status/results for a workflow path."""
        record = self.store.get(self._name(path))
        if not record:
            return {
                "status": "idle",
                "workflow_path": path,
                "current_evaluation": None,
                "results": None,
            }
        if record["status"] == "running" and not self.is_running(path):
            logger.warning("Evaluation %s was abandoned by its replica", path)
            self._update(
                path,
                status="error",
                current_evaluation=None,
                error="The replica running this evaluation stopped before "
                "it finished; start it again.",
            )
            record = self.store.get(self._name(path))
        return {"workflow_path": path, **record}

    def is_running(self, path: str) -> bool:
        """True when an evaluation is in progress for the path."""
        return self.store.held(self._name(path))

    def start(self, workflow: WorkflowConfig) -> str | None:
        """Start an evaluation in the background; return its start time.

        Returns None when one is already running (on any replica).
        """
        path = workflow.path
        if not self.store.claim(self._name(path)):
            return None
        started_at = datetime.now(timezone.utc).isoformat()
        self.store.delete(self._cancel_name(path))
        self.store.put(
            self._name(path),
            {
                "status": "running",
                "current_evaluation": path,
                "started_at": started_at,
                "cancelled": False,
                "results": None,
                "error": None,
            },
        )
        self._tasks[path] = asyncio.create_task(self._run(workflow))
        return started_at

    def cancel(self, path: str) -> bool:
        """Cancel a running evaluation.

        Returns False if none was running.
        """
        if not self.is_running(path):
            return False
        self.store.put(self._cancel_name(path), {"cancelled": True})
        self._mark_cancelled(path)
        task = self._tasks.get(path)
        if task and not task.done():
            task.cancel()
        return True

    def _mark_cancelled(self, path: str) -> None:
        self._update(
            path,
            status="cancelled",
            cancelled=True,
            current_evaluation=None,
            error="Evaluation was cancelled by user",
        )

    def _is_cancelled(self, path: str) -> bool:
        return self.store.get(self._cancel_name(path)) is not None

    def _check_cancelled(self, path: str) -> None:
        if self._is_cancelled(path):
            raise EvaluationCancelled()

    async def _run(self, workflow: WorkflowConfig) -> None:
        path = workflow.path
        lease = self._name(path)
        beat = (
            asyncio.create_task(self.store.heartbeat(lease))
            if self.store.shared
            else None
        )
        try:
            results = await self._run_all(workflow)
            if self._is_cancelled(path):
                raise EvaluationCancelled()
            self._update(
                path,
                status="completed",
                current_evaluation=None,
                results=results,
            )
        except (EvaluationCancelled, asyncio.CancelledError):
            logger.info("Evaluation cancelled for %s", path)
            self._mark_cancelled(path)
        except Exception as e:
            logger.exception("Evaluation failed for %s", path)
            self._update(
                path, status="error", current_evaluation=None, error=str(e)
            )
        finally:
            if beat:
                beat.cancel()
            self.store.release(lease)

    async def _run_all(self, workflow: WorkflowConfig) -> dict[str, Any]:
        start = time.monotonic()
        case_results, errors = [], []
        for case in self.cases[workflow.path]:
            result = await self._run_case(workflow, case)
            case_results.append(result)
            if not result["passed"]:
                for run in result["runs"]:
                    for step in run["steps"]:
                        for exp in step["expectations"]:
                            if not exp["passed"] and exp.get("error"):
                                errors.append(
                                    f"Case '{result['id']}', run {run['run']}, "
                                    f"step {step['step']} ({exp['type']}): "
                                    f"{exp['error']}"
                                )
        passed = sum(1 for c in case_results if c["passed"])
        out = {
            "total_cases": len(case_results),
            "passed_cases": passed,
            "failed_cases": len(case_results) - passed,
            "duration": time.monotonic() - start,
            "cases": case_results,
        }
        if errors:
            out["errors"] = errors
        return out

    async def _run_case(
        self, workflow: WorkflowConfig, case: dict
    ) -> dict[str, Any]:
        runs, pass_count = [], 0
        for run_idx in range(case["repeat"]):
            self._check_cancelled(workflow.path)
            run_start = time.monotonic()
            run = {
                "run": run_idx + 1,
                "passed": True,
                "steps": [],
                "duration": 0.0,
            }
            for step_idx, step in enumerate(case["steps"]):
                self._check_cancelled(workflow.path)
                step_result = await self._run_step(workflow, step, step_idx)
                run["steps"].append(step_result)
                if not step_result["passed"]:
                    run["passed"] = False
            run["duration"] = time.monotonic() - run_start
            runs.append(run)
            pass_count += run["passed"]
        return {
            "id": case["id"],
            "passed": pass_count >= case["threshold"],
            "runs": runs,
            "pass_count": pass_count,
            "fail_count": case["repeat"] - pass_count,
            "threshold": case["threshold"],
            "repeat": case["repeat"],
        }

    async def _run_step(
        self, workflow: WorkflowConfig, step: dict, idx: int
    ) -> dict:
        started = time.monotonic()
        messages = [{"role": "user", "content": step["content"]}]
        try:
            outcome = await run_workflow(
                self.config, workflow, messages, max_tokens=step["max_tokens"]
            )
        except WorkflowError as e:
            if not e.is_output_error:
                raise  # LLM unreachable: stop the evaluation with status=error
            return {
                "step": idx + 1,
                "duration": time.monotonic() - started,
                "actual": e.llm_response or "",
                "expectations": [
                    {"type": "guardrail", "passed": False, "error": e.message}
                ],
                "passed": False,
            }
        parsed = outcome.result
        text = parsed if isinstance(parsed, str) else json.dumps(parsed)
        checks = []
        for exp in step["expectations"]:
            res = validate_expectation(parsed, text, exp)
            checks.append(
                {
                    "type": exp["type"],
                    "passed": res["passed"],
                    "error": res.get("error"),
                }
            )
        return {
            "step": idx + 1,
            "duration": time.monotonic() - started,
            "actual": text,
            "expectations": checks,
            "passed": all(c["passed"] for c in checks),
        }
