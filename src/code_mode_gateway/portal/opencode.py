"""Build OpenCode client configuration for the Code Mode gateway."""

import json
from typing import Any


def opencode_config(mcp_url: str, *, v2: bool) -> str:
    """Serialize an OpenCode V1 or V2 MCP configuration for ``mcp_url``."""
    remote: dict[str, Any] = {
        "type": "remote",
        "url": mcp_url,
        "oauth": False,
        "headers": {"Authorization": "Bearer {env:CODEMODE_MCP_TOKEN}"},
    }
    if v2:
        remote["codemode"] = False
    servers = {"codemode": remote}
    settings = {"$schema": "https://opencode.ai/config.json"}
    return json.dumps({**settings, "mcp": {"servers": servers} if v2 else servers}, indent=2)
