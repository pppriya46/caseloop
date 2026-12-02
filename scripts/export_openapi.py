"""Print the REST API's OpenAPI description (JSON). The web UI generates its
TypeScript types from it:  cd web && npm run gen:api"""

from __future__ import annotations

import json
import sys

from caseloop.apps.api.main import create_app
from caseloop.core.storage import LocalStorage


def main() -> None:
    app = create_app(session_scope=lambda: None, storage=LocalStorage("/tmp/unused"),
                     seed_on_startup=False)
    spec = app.openapi()
    spec["paths"] = {p: v for p, v in spec["paths"].items() if not p.startswith("/mcp")}
    json.dump(spec, sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
