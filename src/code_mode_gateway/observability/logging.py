"""Configure structured logging without request or response payloads."""

import json
import logging
from datetime import UTC, datetime


class PayloadFreeFormatter(logging.Formatter):
    """Render safe JSON log records while suppressing dependency messages."""

    def format(self, record: logging.LogRecord) -> str:
        """Format one record as a payload-free JSON object."""
        internal = record.name.startswith("code_mode_gateway.")
        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "event": record.getMessage() if internal else "dependency_log",
            },
        )


def configure_logging() -> None:
    """Install the payload-free formatter on application and dependency logs."""
    handler = logging.StreamHandler()
    handler.setFormatter(PayloadFreeFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # FastMCP owns a rich handler by default. Use the root sink for dependency logs as well.
    for name in ("fastmcp", "mcp", "httpx2", "uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
