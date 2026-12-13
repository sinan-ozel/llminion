"""Entry point: load the YAML config, serve REST + MCP on one port."""

import logging
import os
import sys

import uvicorn
from fastapi import FastAPI

from . import __version__
from .api import create_api
from .config import Config, load_config
from .evaluation import Evaluator
from .jobs import JobStore
from .mcp_tools import create_mcp
from .state import State


class _SuppressMCPUnionValidation(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not record.getMessage().startswith("Failed to validate request:")


logging.getLogger().addFilter(_SuppressMCPUnionValidation())


def create_app(config: Config | None = None) -> FastAPI:
    """Build the ASGI app: REST routes first, MCP mounted at /mcp."""
    config = config or load_config()
    state = State(config.state)
    jobs = JobStore(config, state)
    evaluator = Evaluator(config, state)
    mcp_app = create_mcp(config).http_app(path="/mcp")
    app = create_api(
        config, jobs, evaluator, version=__version__, lifespan=mcp_app.lifespan
    )
    app.mount("/", mcp_app)
    return app


def main() -> None:
    """Run the server, or with ``--check [PATH]`` only validate the config."""
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        path = sys.argv[2] if len(sys.argv) > 2 else None
        try:
            config = load_config(path)
            create_app(config)
        except Exception as e:
            print(f"Configuration is invalid: {e}", file=sys.stderr)
            sys.exit(1)
        names = ", ".join(wf.name for wf in config.workflows)
        print(f"Configuration OK: {len(config.workflows)} workflows ({names})")
        return
    uvicorn.run(
        create_app(),
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8000")),
    )


if __name__ == "__main__":
    main()
