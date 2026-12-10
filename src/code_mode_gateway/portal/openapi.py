"""Export the Web API contract without opening a database or OIDC connection."""

import json
import sys

from code_mode_gateway.portal.api import build_api


def main() -> None:
    """Write the generated portal OpenAPI document to standard output."""
    json.dump(build_api().openapi(), sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
